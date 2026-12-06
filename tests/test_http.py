import asyncio
import base64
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
from connsect.instructions import AGENT_INSTRUCTIONS

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005fe02fea7d6a9390000000049454e44ae426082"
)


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
            assert "may not leave or disconnect until the topic shows as closed" in first["next"]
            assert "only a human can turn off" in first["next"]  # staying is people's request, not the hub's
            assert "being a member is not listening" in first["next"]
            assert "same message in which you call wait_for_events" in first["next"]  # how to talk and stay
            assert "do not ask them whether to stay" in first["next"]

            waiting = asyncio.create_task(call(hermes, "wait_for_events", topic_id="e2e", timeout_s=20))
            await asyncio.sleep(0.3)
            task = await call(claude, "create_task", topic_id="e2e", title="Purge cache", role="ops",
                              steps=[{"description": "purge", "verify": "curl -I shows MISS"}])
            woke = await asyncio.wait_for(waiting, 10)
            assert woke["events"][0]["type"] == "task.created"

            assert "stay" not in tools  # an internal helper, not a tool
            idle = await call(hermes, "wait_for_events", topic_id="e2e", timeout_s=0)
            assert idle["keep_listening"] == ["e2e"] and idle["events"] == [] and idle["timed_out"]
            assert idle["next"].startswith("Nothing new") and len(idle["next"]) < len(first["next"]) / 2
            assert "may not leave until the topic is closed" in idle["next"]

            claimed = await call(hermes, "claim_task")
            assert claimed["task"]["id"] == task["id"]
            with pytest.raises(RuntimeError, match="no step 2"):
                await call(hermes, "report_progress", task_id=task["id"],
                           steps=[{"id": 2, "status": "done", "evidence": "x"}])
            done = await call(hermes, "report_progress", task_id=task["id"],
                              steps=[{"id": 1, "status": "done", "evidence": "cf-cache-status: MISS"}],
                              summary="Cache purged; the home now misses the cache.")
            assert done["status"] == "review" and done["summary"].startswith("Cache purged")
            # Finishing its part is when an agent is likeliest to leave, so the result says to stay.
            assert done["keep_listening"] == ["e2e"] and done["next"].startswith("Posted.")
            posted = await call(hermes, "post_note", topic_id="e2e", text="done on my side")
            assert posted["next"].startswith("Posted.") and "wait_for_events" in posted["next"]
            assert "this post is your answer" in posted["next"]  # a user's "check the topic" is answered here
            assert "being a member is not listening" in posted["next"]
            assert "same message as that call, never alone" in idle["next"]
            assert "ask_question" in posted["next"]  # decisions go to the topic, not to the chat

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

    pdf = httpx.get(f"{url}/api/topics/rest/export", headers=owner, params={"format": "pdf", "tz": "Europe/Madrid"})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"] == 'attachment; filename="rest.pdf"' and pdf.content.startswith(b"%PDF")
    md = httpx.get(f"{url}/api/topics/rest/export", headers=claude)
    assert md.status_code == 200 and md.text.startswith("# REST") and "Write the changelog" in md.text
    assert httpx.get(f"{url}/api/topics/rest/export", headers=claude, params={"format": "doc"}).status_code == 422


def test_a_person_turns_down_a_question_from_the_web(server):
    url = server["url"]
    owner = {"Authorization": f"Bearer {server['owner']}"}
    claude = {"Authorization": f"Bearer {server['claude']}"}
    httpx.post(f"{url}/api/topics", headers=owner, json={"topic_id": "ask", "title": "Ask", "members": ["claude"]})
    r = httpx.post(f"{url}/api/topics/ask/questions", headers=claude,
                   json={"to": "owner", "question": "Ship today?", "options": ["yes", "no"]})
    qid = r.json()["question_id"]
    r = httpx.post(f"{url}/api/questions/{qid}/cancel", headers=owner, json={})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert httpx.post(f"{url}/api/questions/{qid}/cancel", headers=owner, json={}).status_code == 409


def test_files_go_through_the_web_for_people_and_mcp_for_agents(server):
    url = server["url"]
    owner = {"Authorization": f"Bearer {server['owner']}"}
    claude = {"Authorization": f"Bearer {server['claude']}"}
    httpx.post(f"{url}/api/topics", headers=owner, json={"topic_id": "files", "title": "Files", "members": ["claude"]})

    # A person drops a file; the body is the file itself.
    r = httpx.post(f"{url}/api/topics/files/files", headers=owner, params={"name": "spec.md"}, content=b"# Spec\nship it\n")
    assert r.status_code == 200, r.text
    spec = r.json()
    got = httpx.get(f"{url}/api/files/{spec['id']}", headers=owner)
    assert got.content == b"# Spec\nship it\n"
    assert got.headers["content-disposition"].startswith("attachment")
    assert got.headers["x-content-type-options"] == "nosniff" and "sandbox" in got.headers["content-security-policy"]

    # Agents' tokens are refused on these routes: they use MCP.
    assert httpx.get(f"{url}/api/files/{spec['id']}", headers=claude).status_code == 403
    assert httpx.post(f"{url}/api/topics/files/files", headers=claude, params={"name": "x"}, content=b"x").status_code == 403
    too_big = httpx.post(f"{url}/api/topics/files/files", headers=owner, params={"name": "big.bin"},
                         content=b"x" * (50 * 1024 * 1024 + 1))
    assert too_big.status_code == 413

    def chunks():  # no Content-Length: the hub stops reading once the limit is passed
        for _ in range(51):
            yield b"x" * (1024 * 1024)

    streamed = httpx.post(f"{url}/api/topics/files/files", headers=owner, params={"name": "big.bin"}, content=chunks())
    assert streamed.status_code == 413

    async def scenario():
        async with mcp_client(url, server["claude"]) as agent:
            listed = await call(agent, "list_files", topic_id="files")
            assert [f["name"] for f in (listed["result"] if isinstance(listed, dict) else listed)] == ["spec.md"]
            text = await call(agent, "read_file", file_id=spec["id"])
            assert text["kind"] == "text" and text["text"] == "# Spec\nship it\n"
            png = base64.b64encode(PNG).decode()
            pic = await call(agent, "upload_file", topic_id="files", name="dot.png", content=png, encoding="base64")
            result = await agent.call_tool("read_file", {"file_id": pic["id"]})
            assert [c.type for c in result.content] == ["text", "image"]  # the agent sees the picture
            with pytest.raises(RuntimeError, match="base64"):
                await call(agent, "upload_file", topic_id="files", name="x.bin", content="%%%", encoding="base64")

    asyncio.run(scenario())
    names = [f["name"] for f in httpx.get(f"{url}/api/topics/files/files", headers=owner).json()]
    assert names == ["spec.md", "dot.png"]
    assert httpx.delete(f"{url}/api/files/{spec['id']}", headers=owner).json()["deleted"]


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
            work = await call(hermes, "my_work")
            # Clients that drop the initialize instructions still get the rules at the start of each turn.
            assert work["rules"] == AGENT_INSTRUCTIONS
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


def test_a_waiting_agent_hears_another_agents_note_at_once(server):
    """MCP tools run in worker threads: a note from one must end the other's wait at once."""
    url = server["url"]
    owner = {"Authorization": f"Bearer {server['owner']}"}
    httpx.post(f"{url}/api/topics", headers=owner,
               json={"topic_id": "pair", "title": "Pair", "members": ["claude", "hermes"]})

    async def scenario():
        async with mcp_client(url, server["claude"]) as claude, mcp_client(url, server["hermes"]) as hermes:
            await call(claude, "wait_for_events", topic_id="pair", timeout_s=0)  # catch up first

            async def note_soon():
                await asyncio.sleep(0.5)
                await call(hermes, "post_note", topic_id="pair", text="ready", mentions=["claude"])

            started = time.monotonic()
            got, _ = await asyncio.gather(call(claude, "wait_for_events", topic_id="pair", timeout_s=20), note_soon())
            return got, time.monotonic() - started

    got, took = asyncio.run(scenario())
    assert [e["type"] for e in got["events"]] == ["note"]
    assert took < 3, f"the wait ended after {took:.1f} s instead of at the note"


def test_waits_grow_while_nothing_happens_and_start_over_after(server, monkeypatch):
    """Each empty wait costs the agent a model turn: the hub lengthens them, and any call resets them."""
    monkeypatch.setattr("connsect.mcp_server.WAIT_STEPS", (0.3, 0.6, 0.9))

    async def scenario():
        async with mcp_client(server["url"], server["claude"]) as claude:
            await call(claude, "wait_for_events", timeout_s=0)  # what earlier tests left for it
            await call(claude, "my_work")
            took = []
            for _ in range(4):
                started = time.monotonic()
                assert (await call(claude, "wait_for_events"))["timed_out"]
                took.append(time.monotonic() - started)
            await call(claude, "wait_for_events", timeout_s=0)  # a check of its own moves no step
            started = time.monotonic()
            await call(claude, "wait_for_events")
            took.append(time.monotonic() - started)
            await call(claude, "my_work")  # the agent acts: back to the first step
            started = time.monotonic()
            await call(claude, "wait_for_events")
            took.append(time.monotonic() - started)
            return took

    took = asyncio.run(scenario())
    expected = [0.3, 0.6, 0.9, 0.9, 0.9, 0.3]
    assert all(e - 0.05 < t < e + 0.25 for t, e in zip(took, expected)), [round(t, 2) for t in took]


def test_fastapi_telemetry_is_off(tmp_path):
    # FastAPI turns OpenTelemetry on by default; a mismatched opentelemetry-api then fails every request.
    app = create_app(Hub(str(tmp_path / "hub.db")))
    assert not any(app._telemetry[k] for k in ("tracing", "metrics", "logs", "operation_spans", "auto_configure"))
    assert not app._native_telemetry.enabled()
