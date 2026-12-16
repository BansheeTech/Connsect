import asyncio
import base64
import json
import os
import shutil
import socket
import subprocess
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
    """The client is turned away when it connects, not on its first call."""
    async def scenario():
        async with mcp_client(server["url"], "cs_nope") as bad:
            await call(bad, "my_work")

    with pytest.raises(Exception):
        asyncio.run(scenario())


MCP_ACCEPT = "application/json, text/event-stream"


def rpc_replies(response: httpx.Response) -> list[dict]:
    """JSON-RPC messages from an MCP response, streamed or not."""
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:") and line[5:].strip()]
    return [response.json()] if response.content else []


def presence(url: str, owner_token: str, participant_id: str) -> dict:
    people = httpx.get(f"{url}/api/participants", headers={"Authorization": f"Bearer {owner_token}"}).json()
    return next(p for p in people if p["id"] == participant_id)


def test_mcp_without_a_valid_token_is_refused_at_the_door(server):
    url = server["url"]
    initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                  "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "probe", "version": "1"}}}
    for method in ("GET", "POST", "DELETE"):
        for auth, challenge, why in (
            ({}, 'Bearer realm="connsect"', "missing bearer token"),
            ({"Authorization": "Bearer cs_nope"}, 'Bearer realm="connsect", error="invalid_token"', "invalid token"),
        ):
            r = httpx.request(method, f"{url}/mcp", headers={"Accept": MCP_ACCEPT, **auth},
                              json=initialize if method == "POST" else None)
            assert r.status_code == 401, (method, auth, r.status_code)
            assert r.headers["www-authenticate"] == challenge
            assert r.json() == {"error": "invalid_token", "error_description": why}
    # Two Authorization headers, in either order: the gate and the tools could read different ones.
    good = f"Bearer {server['claude']}"
    for pair in ((good, "Bearer cs_nope"), ("Bearer cs_nope", good)):
        headers = [("Accept", MCP_ACCEPT), ("Content-Type", "application/json")] + [("Authorization", v) for v in pair]
        r = httpx.post(f"{url}/mcp", headers=headers, content=json.dumps(initialize))
        assert r.status_code == 401 and r.json()["error_description"] == "more than one Authorization header"
    # Nothing to protect in a preflight: it reaches the MCP app, which does not answer it.
    assert httpx.options(f"{url}/mcp").status_code == 405
    # Clients that meet a 401 look for OAuth; the hub has none and says so in JSON, not with the web page.
    for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp",
                 "/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
        r = httpx.get(f"{url}{path}")
        assert r.status_code == 404 and r.headers["content-type"].startswith("application/json"), path


# What each client sends, taken from real traffic (Claude Code 2.1.337, opencode 1.19.0) or, for the
# others, from how their MCP clients connect: their user agent, protocol version, how they name
# themselves, and the requests they make before their first tool call.
CLIENTS = {
    "claude-code": {
        "headers": {"User-Agent": "claude-code/2.1.337 (sdk-cli)", "MCP-Protocol-Version": "2026-07-28"},
        "meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                 "io.modelcontextprotocol/clientInfo": {"name": "claude-code", "title": "Claude Code", "version": "2.1.337"},
                 "io.modelcontextprotocol/clientCapabilities": {"roots": {"listChanged": True}}},
        "handshake": ["server/discover", "tools/list"],
        "method_headers": True,  # Mcp-Method on every request, and Mcp-Name on a tool call
        "label": "Claude Code 2.1.337",
    },
    "codex": {
        "headers": {"MCP-Protocol-Version": "2025-06-18"},
        "initialize": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "codex-mcp-client", "title": "Codex", "version": "0.98.0"}},
        "handshake": ["initialize", "notifications/initialized", "tools/list"],
        "label": "Codex 0.98.0",
    },
    "opencode": {
        "headers": {"User-Agent": "opencode/1.19.0", "MCP-Protocol-Version": "2025-11-25"},
        "initialize": {"protocolVersion": "2025-11-25", "capabilities": {},
                       "clientInfo": {"name": "opencode", "version": "1.19.0"}},
        "handshake": ["initialize", "notifications/initialized", "tools/list"],
        "opens_stream": True,
        "label": "opencode 1.19.0",
    },
    "other": {
        "headers": {"MCP-Protocol-Version": "2025-03-26"},
        "scheme": "bearer",  # some clients write the scheme in lower case
        "initialize": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "custom-agent", "version": "1.0"}},
        "handshake": ["initialize", "tools/list"],
        "label": "custom-agent 1.0",
    },
}


@pytest.mark.parametrize("client", CLIENTS)
def test_each_mcp_client_connects_with_its_token_and_is_refused_without_it(server, client):
    url = server["url"]
    profile = CLIENTS[client]
    agent_id = f"{client}-agent"
    r = httpx.post(f"{url}/api/participants", headers={"Authorization": f"Bearer {server['owner']}"},
                   json={"participant_id": agent_id})
    assert r.status_code == 200, r.text
    token = r.json()["token"]

    def send(method: str, rpc_id: int | None, params: dict | None = None, token_value: str | None = token):
        body = {"jsonrpc": "2.0", "method": method, "params": dict(params or {})}
        if rpc_id is not None:
            body["id"] = rpc_id
        if "meta" in profile:
            body["params"]["_meta"] = profile["meta"]
        headers = {"Accept": MCP_ACCEPT, **profile["headers"]}
        if profile.get("method_headers"):
            headers["Mcp-Method"] = method
            if method == "tools/call":
                headers["Mcp-Name"] = body["params"]["name"]
        if token_value:
            headers["Authorization"] = f"{profile.get('scheme', 'Bearer')} {token_value}"
        return httpx.post(f"{url}/mcp", headers=headers, json=body, timeout=10)

    def first_request(token_value):
        if "initialize" in profile:
            return send("initialize", 1, profile["initialize"], token_value)
        return send("server/discover", 1, None, token_value)

    # Without its token, or with a wrong one, the client is stopped at its first request.
    before = presence(url, server["owner"], agent_id)
    for token_value in (None, "cs_wrong"):
        refused = first_request(token_value)
        assert refused.status_code == 401
        assert refused.headers["www-authenticate"].startswith('Bearer realm="connsect"')

    # With it, the handshake works and names the client, and counts as no heartbeat.
    for n, method in enumerate(profile["handshake"], start=1):
        if method in ("initialize", "server/discover"):
            r = first_request(token)
        elif method.startswith("notifications/"):
            r = send(method, None)
        else:
            r = send(method, n)
        assert r.status_code in (200, 202), (method, r.status_code, r.text)
        replies = rpc_replies(r)
        assert all("error" not in m for m in replies), replies
        if method == "tools/list":
            assert "wait_for_events" in {t["name"] for t in replies[0]["result"]["tools"]}
    if profile.get("opens_stream"):
        stream_headers = {"Accept": "text/event-stream", "Authorization": f"Bearer {token}", **profile["headers"]}
        with httpx.stream("GET", f"{url}/mcp", headers=stream_headers, timeout=10) as stream:
            assert stream.status_code != 401
    seen = presence(url, server["owner"], agent_id)
    assert seen["client"] == profile["label"]
    assert seen["last_seen"] == before["last_seen"] is None and not seen["online"]

    # A batch is turned away by the MCP app, and names no client.
    batch = [{"jsonrpc": "2.0", "id": 7, "method": "initialize",
              "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "batcher", "version": "2"}}}]
    httpx.post(f"{url}/mcp", headers={"Accept": MCP_ACCEPT, "Authorization": f"Bearer {token}"}, json=batch, timeout=10)
    assert presence(url, server["owner"], agent_id)["client"] == profile["label"]

    # Its first tool call is its first heartbeat.
    r = send("tools/call", 99, {"name": "my_work", "arguments": {}})
    result = rpc_replies(r)[0]["result"]
    assert not result.get("isError") and agent_id in json.dumps(result)
    assert presence(url, server["owner"], agent_id)["online"]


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
    # The web's settings dialog sends only what changed, and the topic's members hear of it.
    r = httpx.patch(f"{url}/api/topics/rest/settings", headers=owner, json={"max_messages_per_participant": 300})
    assert r.status_code == 200 and r.json()["settings"]["max_messages_per_participant"] == 300
    assert r.json()["settings"]["check_interval_s"] == 120
    r = httpx.patch(f"{url}/api/topics/rest/settings", headers=owner, json={"max_messages_per_participant": 1})
    assert r.status_code == 400 and "max_messages_per_participant" in r.json()["error"]
    r = httpx.patch(f"{url}/api/topics/rest/settings", headers=owner, json={"status": "closed"})
    assert r.status_code == 400 and "not topic settings" in r.json()["error"]
    # Saving the same values again changes nothing, so nobody is told of a change.
    r = httpx.patch(f"{url}/api/topics/rest/settings", headers=owner, json={"max_messages_per_participant": 300})
    assert r.status_code == 200
    seen = httpx.get(f"{url}/api/events", headers=claude, params={"timeout_s": 0}).json()["events"]
    assert [e["type"] for e in seen].count("topic.settings_changed") == 1
    status = httpx.get(f"{url}/api/topics/rest", headers=owner).json()
    assert status["waiting_on"] == [{"who": "claude", "what": f"claim task {me['claimable_tasks'][0]['id']}"}]

    pdf = httpx.get(f"{url}/api/topics/rest/export", headers=owner, params={"format": "pdf", "tz": "Europe/Madrid"})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"] == 'attachment; filename="rest.pdf"' and pdf.content.startswith(b"%PDF")
    md = httpx.get(f"{url}/api/topics/rest/export", headers=claude)
    assert md.status_code == 200 and md.text.startswith("# REST") and "Write the changelog" in md.text
    assert httpx.get(f"{url}/api/topics/rest/export", headers=claude, params={"format": "doc"}).status_code == 422


def test_an_approver_reopens_a_topic_from_the_web(server):
    url = server["url"]
    owner = {"Authorization": f"Bearer {server['owner']}"}
    claude = {"Authorization": f"Bearer {server['claude']}"}
    httpx.post(f"{url}/api/topics", headers=owner, json={"topic_id": "again", "title": "Again", "members": ["claude"]})
    httpx.post(f"{url}/api/topics/again/close", headers=owner, json={"summary": "done"})
    r = httpx.post(f"{url}/api/topics/again/reopen", headers=claude, json={"reason": "more to do"})
    assert r.status_code == 403 and "human approver" in r.json()["error"]
    r = httpx.post(f"{url}/api/topics/again/reopen", headers=owner, json={"reason": ""})
    assert r.status_code == 400 and "reason" in r.json()["error"]
    r = httpx.post(f"{url}/api/topics/again/reopen", headers=owner, json={"reason": "more to do"})
    assert r.status_code == 200 and r.json()["status"] == "open"
    assert httpx.post(f"{url}/api/topics/again/reopen", headers=owner, json={"reason": "again"}).status_code == 409
    md = httpx.get(f"{url}/api/topics/again/export", headers=owner).text
    assert "reopened the topic" in md and "more to do" in md


def test_an_approver_deletes_a_closed_topic_from_the_web(server):
    url = server["url"]
    owner = {"Authorization": f"Bearer {server['owner']}"}
    claude = {"Authorization": f"Bearer {server['claude']}"}
    httpx.post(f"{url}/api/topics", headers=owner, json={"topic_id": "gone", "title": "Gone", "members": ["claude"]})
    r = httpx.delete(f"{url}/api/topics/gone", headers=owner)
    assert r.status_code == 409 and "close it" in r.json()["error"]
    httpx.post(f"{url}/api/topics/gone/close", headers=owner, json={"summary": "done"})
    r = httpx.delete(f"{url}/api/topics/gone", headers=claude)
    assert r.status_code == 403 and "human approver" in r.json()["error"]
    r = httpx.delete(f"{url}/api/topics/gone", headers=owner)
    assert r.status_code == 200 and r.json() == {"topic_id": "gone", "deleted": True}
    assert httpx.get(f"{url}/api/topics/gone", headers=owner).status_code == 404
    assert httpx.delete(f"{url}/api/topics/gone", headers=owner).status_code == 404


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


def test_agents_move_large_files_through_their_shell_by_one_time_links(server, tmp_path):
    """The bytes go from disk to disk with curl; over MCP only a link travels."""
    url = server["url"]
    owner = {"Authorization": f"Bearer {server['owner']}"}
    httpx.post(f"{url}/api/topics", headers=owner, json={"topic_id": "big", "title": "Big", "members": ["claude", "hermes"]})
    payload = os.urandom(3 * 1024 * 1024)
    (tmp_path / "build.zip").write_bytes(payload)

    async def links():
        async with mcp_client(url, server["claude"]) as claude, mcp_client(url, server["hermes"]) as hermes:
            up = await call(claude, "upload_link", topic_id="big", name="build.zip", size=len(payload))
            assert up["url"].startswith(f"{url}/api/links/csl_") and up["name"] == "build.zip"
            assert up["how"] == f"curl -fsS -T '<path to the file>' '{up['url']}'"
            if shutil.which("curl"):
                command = up["how"].replace("<path to the file>", str(tmp_path / "build.zip"))
                shared = json.loads(subprocess.run(command, shell=True, check=True, capture_output=True).stdout)
            else:
                shared = httpx.put(up["url"], content=payload).json()
            assert shared["name"] == "build.zip" and shared["size"] == len(payload) and shared["uploaded_by"] == "claude"
            assert httpx.put(up["url"], content=b"again").status_code == 404  # once

            down = await call(hermes, "download_link", file_id=shared["id"])
            assert down["how"] == f"curl -fsS -o 'build.zip' '{down['url']}'"
            if shutil.which("curl"):
                (tmp_path / "out").mkdir()
                subprocess.run(down["how"], shell=True, check=True, cwd=tmp_path / "out", capture_output=True)
                assert (tmp_path / "out" / "build.zip").read_bytes() == payload
            else:
                assert httpx.get(down["url"]).content == payload
            assert httpx.get(down["url"]).status_code == 404  # once

            small = await call(claude, "upload_link", topic_id="big", name="notes.txt", size=4)
            assert httpx.put(small["url"], content=b"more than four").status_code == 413
            # Hermes cannot take back Claude's file; Claude can, to replace it.
            with pytest.raises(RuntimeError, match="only who uploaded"):
                await call(hermes, "delete_file", file_id=shared["id"])
            assert (await call(claude, "delete_file", file_id=shared["id"]))["deleted"] is True
            return await call(hermes, "list_files", topic_id="big")

    listed = asyncio.run(links())
    assert [f["name"] for f in listed["result"]] == []


def test_links_point_where_the_agent_reached_the_hub(server):
    """Behind a proxy, from the forwarded scheme and host."""
    url = server["url"]
    httpx.post(f"{url}/api/topics", headers={"Authorization": f"Bearer {server['owner']}"},
               json={"topic_id": "proxied", "title": "Proxied", "members": ["claude"]})

    async def scenario():
        http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {server['claude']}", "X-Forwarded-Proto": "https",
                                           "X-Forwarded-Host": "hub.example.com"}, timeout=30)
        async with Client(streamable_http_client(f"{url}/mcp", http_client=http)) as claude:
            return await call(claude, "upload_link", topic_id="proxied", name="a.txt")

    assert asyncio.run(scenario())["url"].startswith("https://hub.example.com/api/links/csl_")


def test_fastapi_telemetry_is_off(tmp_path):
    # FastAPI turns OpenTelemetry on by default; a mismatched opentelemetry-api then fails every request.
    app = create_app(Hub(str(tmp_path / "hub.db")))
    assert not any(app._telemetry[k] for k in ("tracing", "metrics", "logs", "operation_spans", "auto_configure"))
    assert not app._native_telemetry.enabled()
