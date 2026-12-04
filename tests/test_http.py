import asyncio
import json
import socket
import threading
import time

import httpx
import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from connsect.api import create_app
from connsect.hub import Hub


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    hub = Hub(str(tmp_path_factory.mktemp("db") / "hub.db"))
    _, claude = hub.add_participant("claude", "agent")
    _, hermes = hub.add_participant("hermes", "agent", roles=["ops"])
    _, owner = hub.add_participant("owner", "human", can_approve=True)
    port = free_port()
    config = uvicorn.Config(create_app(hub), host="127.0.0.1", port=port, log_level="warning")
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield {"url": f"http://127.0.0.1:{port}", "claude": claude, "hermes": hermes, "owner": owner}
    srv.should_exit = True
    thread.join(5)


def mcp_client(url: str, token: str) -> Client:
    http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=httpx2.Timeout(30, read=120))
    return Client(streamable_http_client(f"{url}/mcp", http_client=http))


async def call(client: Client, tool: str, **args):
    result = await client.call_tool(tool, args)
    text = "".join(getattr(c, "text", "") for c in result.content)
    if result.is_error:
        raise RuntimeError(text)
    return result.structured_content if result.structured_content is not None else json.loads(text)


def test_mcp_round_trip(server):
    url = server["url"]

    async def scenario():
        async with mcp_client(url, server["claude"]) as claude, mcp_client(url, server["hermes"]) as hermes:
            tools = {t.name for t in (await claude.list_tools()).tools}
            assert {"open_topic", "create_task", "wait_for_events", "report_progress"} <= tools
            assert "decide_approval" not in tools  # agents cannot approve

            await call(claude, "open_topic", topic_id="e2e", title="E2E", goal="prove it", members=["hermes"])
            first = await call(hermes, "wait_for_events", topic_id="e2e", timeout_s=5)
            assert [e["type"] for e in first["events"]] == ["topic.opened"]
            assert first["keep_listening"] == ["e2e"]
            assert "Do not end your turn" in first["next"]

            waiting = asyncio.create_task(call(hermes, "wait_for_events", topic_id="e2e", timeout_s=20))
            await asyncio.sleep(0.3)
            task = await call(claude, "create_task", topic_id="e2e", title="Purge cache", role="ops",
                              steps=[{"description": "purge", "verify": "curl -I shows MISS"}])
            woke = await asyncio.wait_for(waiting, 10)
            assert woke["events"][0]["type"] == "task.created"

            claimed = await call(hermes, "claim_task")
            assert claimed["task"]["id"] == task["id"]
            with pytest.raises(RuntimeError, match="no step 2"):
                await call(hermes, "report_progress", task_id=task["id"],
                           steps=[{"id": 2, "status": "done", "evidence": "x"}])
            done = await call(hermes, "report_progress", task_id=task["id"],
                              steps=[{"id": 1, "status": "done", "evidence": "cf-cache-status: MISS"}],
                              summary="Cache purged; the home now misses the cache.")
            assert done["status"] == "review" and done["summary"].startswith("Cache purged")

            reviewed = await call(claude, "review_task", task_id=task["id"], accept=True)
            assert reviewed["status"] == "done"
            closed = await call(claude, "close_topic", topic_id="e2e", summary="cache purged and verified")
            assert closed["status"] == "closed"
            after = await call(hermes, "wait_for_events", topic_id="e2e", timeout_s=0)
            assert "topic.closed" in [e["type"] for e in after["events"]]
            assert "keep_listening" not in after

    asyncio.run(scenario())


def test_bad_token_is_rejected_over_mcp(server):
    async def scenario():
        async with mcp_client(server["url"], "cs_nope") as bad:
            with pytest.raises(RuntimeError, match="invalid token"):
                await call(bad, "my_work")

    asyncio.run(scenario())


def test_rest_for_humans(server):
    url = server["url"]
    owner = {"Authorization": f"Bearer {server['owner']}"}
    claude = {"Authorization": f"Bearer {server['claude']}"}
    assert httpx.get(f"{url}/api/me").status_code == 403
    r = httpx.post(f"{url}/api/topics", headers=owner, json={"topic_id": "rest", "title": "REST", "members": ["claude"]})
    assert r.status_code == 200, r.text
    r = httpx.post(f"{url}/api/topics/rest/tasks", headers=owner, json={
        "title": "Write the changelog", "assignee": "claude",
        "steps": [{"description": "write", "verify": "file exists"}]})
    assert r.status_code == 200
    me = httpx.get(f"{url}/api/me", headers=claude).json()
    assert me["claimable_tasks"][0]["title"] == "Write the changelog"
    r = httpx.patch(f"{url}/api/topics/rest/settings", headers=claude, json={"check_interval_s": 30})
    assert r.status_code == 403 and "human approver" in r.json()["error"]
    status = httpx.get(f"{url}/api/topics/rest", headers=owner).json()
    assert status["waiting_on"] == [{"who": "claude", "what": f"claim task {me['claimable_tasks'][0]['id']}"}]


def test_browser_session_with_csrf_header(server):
    url = server["url"]
    with httpx.Client(base_url=url) as browser:
        assert browser.post("/api/session", json={"token": server["claude"]}).status_code == 403  # agents
        r = browser.post("/api/session", json={"token": server["owner"]})
        assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower()
        assert browser.get("/api/me").status_code == 403  # cookie without the CSRF header
        me = browser.get("/api/me", headers={"X-Connsect": "1"}).json()
        assert me["me"]["id"] == "owner" and "head_seq" in me
        feed = browser.get("/api/events", params={"after": 0, "timeout_s": 0}, headers={"X-Connsect": "1"}).json()
        assert feed["last_seq"] >= 1
        assert browser.delete("/api/session").status_code == 200
        assert browser.get("/api/me", headers={"X-Connsect": "1"}).status_code == 403


def test_mcp_client_name_and_presence_are_visible(server):
    async def scenario():
        async with mcp_client(server["url"], server["hermes"]) as hermes:
            await call(hermes, "my_work")
            listed = await call(hermes, "list_participants")
            return listed if isinstance(listed, list) else listed["result"]

    listed = asyncio.run(scenario())
    me = next(p for p in listed if p["id"] == "hermes")
    assert me["online"] is True
    owner = {"Authorization": f"Bearer {server['owner']}"}
    people = httpx.get(f"{server['url']}/api/participants", headers=owner).json()
    hermes = next(p for p in people if p["id"] == "hermes")
    assert hermes["client"], "the MCP client's name should be recorded from clientInfo"


def test_approver_adds_an_agent_from_the_web(server):
    url = server["url"]
    owner = {"Authorization": f"Bearer {server['owner']}"}
    claude = {"Authorization": f"Bearer {server['claude']}"}
    body = {"participant_id": "deepseek", "display_name": "DeepSeek", "roles": ["review"]}
    assert httpx.post(f"{url}/api/participants", headers=claude, json=body).status_code == 403
    r = httpx.post(f"{url}/api/participants", headers=owner, json=body)
    assert r.status_code == 200, r.text
    first = r.json()["token"]
    assert httpx.post(f"{url}/api/participants", headers=owner, json=body).status_code == 409

    async def whoami(token: str):
        async with mcp_client(url, token) as client:
            return (await call(client, "my_work"))["me"]["id"]

    assert asyncio.run(whoami(first)) == "deepseek"
    r = httpx.post(f"{url}/api/participants/deepseek/token", headers=owner)
    assert r.status_code == 200
    assert httpx.get(f"{url}/api/me", headers={"Authorization": f"Bearer {first}"}).status_code == 403
    assert asyncio.run(whoami(r.json()["token"])) == "deepseek"
    # Nobody resets a person's token from the web.
    assert httpx.post(f"{url}/api/participants/owner/token", headers=owner).status_code == 403

    # Roles and the close permission change while the agent works, and only an approver changes them.
    caps = f"{url}/api/participants/deepseek/capabilities"
    change = {"roles": ["review", "docs"], "can_close": False}
    assert httpx.put(caps, headers=claude, json=change).status_code == 403
    r = httpx.put(caps, headers=owner, json=change)
    assert r.status_code == 200, r.text
    assert r.json()["roles"] == ["docs", "review"] and r.json()["can_close"] is False
    r = httpx.put(caps, headers=owner, json={"can_close": True})
    assert r.json()["roles"] == ["docs", "review"] and r.json()["can_close"] is True


@pytest.fixture
def receiver():
    """A webhook receiver that records every request it gets."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    got: list[tuple[dict[str, str], bytes]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            # header names are case-insensitive, and urllib sends them as X-github-event
            got.append(({k.lower(): v for k, v in self.headers.items()}, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(202)
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/hook", got
    srv.shutdown()


def test_signed_wake_up_reaches_the_agents_receiver(server, receiver):
    import hashlib
    import hmac

    url = server["url"]
    owner = {"Authorization": f"Bearer {server['owner']}"}
    hook, got = receiver
    r = httpx.put(f"{url}/api/participants/hermes/wake", headers=owner, json={"url": hook})
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    assert r.json()["wakes"] is True

    r = httpx.post(f"{url}/api/participants/hermes/wake/test", headers=owner)
    assert r.json() == {"status": 202}
    assert got[-1][0]["x-github-event"] == "ping"

    # a real event, while hermes is not waiting
    httpx.post(f"{url}/api/topics", headers=owner, json={"topic_id": "wake-me", "title": "Wake", "members": ["hermes"]})
    for _ in range(50):
        if len(got) >= 2:
            break
        time.sleep(0.05)
    headers, body = got[-1]
    assert headers["x-github-event"] == "topic.opened"
    assert headers["x-github-delivery"] == f"hermes-{json.loads(body)['event']['seq']}"
    assert headers["x-hub-signature-256"] == "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert json.loads(body)["event"]["topic"] == "wake-me"

    # an event made by an agent over MCP wakes another agent up too
    httpx.post(f"{url}/api/topics", headers=owner,
               json={"topic_id": "mcp-wake", "title": "MCP wake", "members": ["claude", "hermes"]})
    assert httpx.put(f"{url}/api/participants/claude/wake", headers=owner, json={"url": hook}).status_code == 200
    seen = len(got)

    async def note():
        async with mcp_client(url, server["hermes"]) as client:
            await call(client, "post_note", topic_id="mcp-wake", text="ready", mentions=["claude"])

    asyncio.run(note())
    for _ in range(50):
        if len(got) > seen:
            break
        time.sleep(0.05)
    assert len(got) > seen, "a note posted over MCP did not wake claude up"
    woken = json.loads(got[-1][1])
    assert woken["participant"] == "claude" and woken["event"]["type"] == "note"
