from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE, TransportSecuritySettings
from pydantic import BaseModel, Field
from starlette.routing import Route

from . import DEFAULT_SOURCE_URL, __version__, export, files
from .hub import SWEEP_EVERY_S, Forbidden, Hub, HubError, Participant, TooLarge
from .instructions import AGENT_INSTRUCTIONS
from .mcp_server import bearer, build_mcp
from .models import Kind, ProposalPolicy, StepSpec, StepUpdate, TopicSettings

log = logging.getLogger("connsect")

SESSION_COOKIE = "connsect_session"
# Cross-site requests cannot set a custom header without a CORS preflight, which the hub never grants.
CSRF_HEADER = "x-connsect"
WEB_DIR = Path(__file__).parent / "web"


class OpenTopic(BaseModel):
    topic_id: str
    title: str
    goal: str = ""
    members: list[str] = Field(default_factory=list)
    settings: TopicSettings | None = None


class AddMember(BaseModel):
    participant_id: str


class Icon(BaseModel):
    seed: str | None = None
    color: int | None = None


class DisplayName(BaseModel):
    display_name: str


class NewAgent(BaseModel):
    participant_id: str
    display_name: str | None = None
    roles: list[str] = Field(default_factory=list)
    can_close: bool = True


class Capabilities(BaseModel):
    roles: list[str] | None = None
    can_close: bool | None = None


class CloseTopic(BaseModel):
    summary: str
    cancel_open_tasks: bool = False


class ReopenTopic(BaseModel):
    reason: str


class Note(BaseModel):
    text: str
    mentions: list[str] = Field(default_factory=list)


class CreateTask(BaseModel):
    title: str
    steps: list[StepSpec]
    instructions: str = ""
    assignee: str | None = None
    role: str | None = None
    requires_human_review: bool = False


class Claim(BaseModel):
    task_id: int | None = None
    topic_id: str | None = None


class Report(BaseModel):
    steps: list[StepUpdate]
    note: str = ""
    summary: str = ""


class Review(BaseModel):
    accept: bool
    note: str = ""


class Reason(BaseModel):
    reason: str


class OptionalReason(BaseModel):
    reason: str = ""


class Ask(BaseModel):
    to: str
    question: str
    options: list[str]
    task_id: int | None = None


class Answer(BaseModel):
    option: str


class ApprovalRequest(BaseModel):
    step_id: int
    reason: str


class Decision(BaseModel):
    approve: bool
    note: str = ""


class Propose(BaseModel):
    question: str
    options: list[str]
    policy: ProposalPolicy = ProposalPolicy.MAJORITY
    voters: list[str] | None = None


class Vote(BaseModel):
    option: str
    comment: str = ""


class SignIn(BaseModel):
    token: str


async def current_participant(request: Request, authorization: Annotated[str | None, Header()] = None) -> Participant:
    """Async on purpose: the hub's SQLite connection is only used from the event loop thread, and
    FastAPI would run a plain `def` dependency in a threadpool."""
    hub: Hub = request.app.state.hub
    token = bearer({"authorization": authorization or ""})
    if token:
        return hub.authenticate(token)
    session = request.cookies.get(SESSION_COOKIE)
    if session:
        if request.headers.get(CSRF_HEADER) != "1":
            raise Forbidden(f"cookie sessions need the {CSRF_HEADER}: 1 header")
        return hub.authenticate_session(session)
    raise Forbidden("missing bearer token or session")


Me = Annotated[Participant, Depends(current_participant)]


CLIENT_INFO_META_KEY = "io.modelcontextprotocol/clientInfo"


def _client_info(message: Any) -> dict[str, Any] | None:
    """From `initialize` (handshake clients) or from a request's _meta (newer clients)."""
    if not isinstance(message, dict):
        return None
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return None
    if message.get("method") == "initialize" and isinstance(params.get("clientInfo"), dict):
        return params["clientInfo"]
    meta = params.get("_meta") or {}
    info = meta.get(CLIENT_INFO_META_KEY) if isinstance(meta, dict) else None
    return info if isinstance(info, dict) else None


PARTICIPANT_SCOPE_KEY = "connsect.participant_id"


class BearerGate:
    """Turns away MCP requests without a valid token before they reach the MCP app: a client with a
    missing or wrong token sees a 401 at once instead of a working handshake whose every call fails,
    and nobody without one opens streams or reads the handshake. The check reads the token only and
    counts as no heartbeat; each tool still authenticates its call. OPTIONS passes: browsers never
    send credentials on a preflight, and the MCP app answers it as before."""

    def __init__(self, app: Any, hub: Hub) -> None:
        self.app = app
        self.hub = hub

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return
        sent = [v.decode("latin-1") for k, v in scope.get("headers", []) if k.lower() == b"authorization"]
        # Two Authorization headers are malformed, and the gate and the tools could each read a different
        # one: the handshake would pass under one identity and the calls run under another.
        if len(sent) > 1:
            await self._refuse(send, "more than one Authorization header", bad=True)
            return
        token = bearer({"authorization": sent[0] if sent else ""})
        participant_id = self.hub.token_participant_id(token)
        if participant_id is None:
            await self._refuse(send, "invalid token" if token else "missing bearer token", bad=bool(token))
            return
        scope[PARTICIPANT_SCOPE_KEY] = participant_id
        await self.app(scope, receive, send)

    @staticmethod
    async def _refuse(send: Any, description: str, *, bad: bool) -> None:
        # RFC 6750: no error code when no credentials came, invalid_token when they are wrong.
        challenge = 'Bearer realm="connsect"' + (', error="invalid_token"' if bad else "")
        body = json.dumps({"error": "invalid_token", "error_description": description}).encode()
        await send({
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"www-authenticate", challenge.encode()),
            ],
        })
        await send({"type": "http.response.body", "body": body})


class ClientInfoRecorder:
    """Records which MCP client an agent uses, then hands the untouched body to the MCP app. Runs
    behind BearerGate, which leaves the token's owner in the scope."""

    def __init__(self, app: Any, hub: Hub) -> None:
        self.app = app
        self.hub = hub

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        body = b""
        more = True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                break
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > DEFAULT_MAX_REQUEST_BODY_SIZE:
                break  # let the MCP app reject oversized bodies; don't parse them
        self._record(scope, body)
        replayed = False

        async def replay() -> Any:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": more}
            return await receive()

        await self.app(scope, replay, send)

    def _record(self, scope: Any, body: bytes) -> None:
        if b"clientInfo" not in body:
            return
        try:
            payload = json.loads(body)
        except ValueError:
            return
        # MCP has no batches since 2025-06-18 and the app turns them away, so they name no client either.
        info = _client_info(payload)
        participant_id = scope.get(PARTICIPANT_SCOPE_KEY)
        if info and participant_id:
            name = str(info.get("title") or info.get("name") or "").strip()
            version = str(info.get("version") or "").strip()
            self.hub.record_client(participant_id, f"{name} {version}".strip())


def create_app(
    hub: Hub,
    *,
    host: str = "127.0.0.1",
    allowed_hosts: list[str] | None = None,
    source_url: str | None = None,
) -> FastAPI:
    source_url = source_url or os.environ.get("CONNSECT_SOURCE_URL") or DEFAULT_SOURCE_URL
    mcp = build_mcp(hub)
    security = None
    if allowed_hosts:
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=[f"http://{h}" for h in allowed_hosts] + [f"https://{h}" for h in allowed_hosts],
        )
    # upload_file sends a whole file in one call, base64-encoded: a third larger than the file itself.
    mcp_body = max(DEFAULT_MAX_REQUEST_BODY_SIZE, hub.max_file_bytes * 4 // 3 + files.MB)
    # Responses are streams rather than one JSON body: a long wait_for_events sends pings and progress
    # through it, so proxies and clients do not cut it as an idle request.
    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, json_response=False, host=host, transport_security=security,
        max_request_body_size=mcp_body,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async def sweeper() -> None:
            while True:
                await asyncio.sleep(SWEEP_EVERY_S)
                try:
                    hub.sweep()
                except Exception:
                    log.exception("sweep failed")

        task = asyncio.create_task(sweeper())
        try:
            async with mcp.session_manager.run():
                yield
        finally:
            task.cancel()

    # FastAPI's native OpenTelemetry is on by default; the hub collects no telemetry, and a mismatched
    # opentelemetry-api makes that layer fail on every request, so it stays off entirely.
    off = {"tracing": False, "metrics": False, "logs": False, "operation_spans": False, "auto_configure": False}
    app = FastAPI(title="Connsect hub", version=__version__, lifespan=lifespan, telemetry=off)
    app.state.hub = hub

    @app.exception_handler(HubError)
    async def hub_error(_: Request, exc: HubError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=exc.status)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "version": __version__,
            "source_url": source_url,
            "first_run": hub.first_run(),
            "docker": bool(os.environ.get("CONNSECT_DOCKER")),
            "max_file_bytes": hub.max_file_bytes,
        }

    @app.get("/api/instructions")
    async def instructions() -> dict[str, str]:
        return {"instructions": AGENT_INSTRUCTIONS}

    @app.post("/api/session")
    async def sign_in(body: SignIn, request: Request, response: Response) -> dict[str, Any]:
        p, secret, expires_at = hub.create_session(body.token)
        response.set_cookie(
            SESSION_COOKIE, secret, max_age=int(expires_at - hub.clock()), httponly=True, samesite="strict",
            secure=request.url.scheme == "https", path="/",
        )
        return p.public()

    @app.delete("/api/session")
    async def sign_out(request: Request, response: Response) -> dict[str, bool]:
        hub.end_session(request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    async def my_work(p: Me) -> dict[str, Any]:
        return hub.my_work(p) | {"head_seq": hub.head_seq()}

    @app.get("/api/participants")
    async def participants(p: Me) -> list[dict[str, Any]]:
        return hub.directory(p)

    @app.post("/api/participants")
    async def invite_agent(body: NewAgent, p: Me) -> dict[str, Any]:
        agent, token = hub.invite_agent(p, body.participant_id, body.display_name, body.roles, body.can_close)
        return agent.public() | {"token": token}

    @app.put("/api/participants/{participant_id}/capabilities")
    async def set_capabilities(participant_id: str, body: Capabilities, p: Me) -> dict[str, Any]:
        return hub.set_capabilities(p, participant_id, body.roles, body.can_close).public()

    @app.post("/api/participants/{participant_id}/token")
    async def reset_agent_token(participant_id: str, p: Me) -> dict[str, str]:
        return {"token": hub.reset_agent_token(p, participant_id)}

    @app.delete("/api/participants/{participant_id}")
    async def delete_agent(participant_id: str, p: Me) -> dict[str, bool]:
        hub.delete_agent(p, participant_id)
        return {"ok": True}

    @app.put("/api/participants/{participant_id}/name")
    async def set_name(participant_id: str, body: DisplayName, p: Me) -> dict[str, Any]:
        return hub.set_display_name(p, participant_id, body.display_name).public()

    @app.put("/api/participants/{participant_id}/icon")
    async def set_icon(participant_id: str, body: Icon, p: Me) -> dict[str, Any]:
        return hub.set_icon(p, participant_id, body.seed, body.color).public()

    @app.get("/api/events")
    async def wait(
        p: Me, topic_id: str | None = None, timeout_s: float = 30, after: int | None = None
    ) -> dict[str, Any]:
        """Without `after`: consume this participant's cursor (agents). With `after`: read from that
        sequence number without moving any cursor (browser tabs), and return `last_seq`."""
        if after is not None:
            events, last = await hub.wait_after(p, after, topic_id, timeout_s)
            return {"events": events, "timed_out": not events, "last_seq": last}
        events = await hub.wait(p, topic_id, timeout_s)
        return {"events": events, "timed_out": not events}

    @app.get("/api/topics/{topic_id}/events")
    async def topic_history(p: Me, topic_id: str, before: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
        return hub.topic_history(p, topic_id, before, limit)

    @app.get("/api/topics")
    async def list_topics(p: Me, include_closed: bool = False) -> list[dict[str, Any]]:
        return hub.list_topics(p, include_closed)

    @app.post("/api/topics")
    async def open_topic(p: Me, body: OpenTopic) -> dict[str, Any]:
        return hub.open_topic(p, body.topic_id, body.title, body.goal, body.members, body.settings)

    @app.get("/api/topics/{topic_id}")
    async def topic_status(p: Me, topic_id: str) -> dict[str, Any]:
        return hub.topic_status(p, topic_id)

    @app.get("/api/topics/{topic_id}/export")
    async def export_topic(
        p: Me, topic_id: str, format: Literal["md", "pdf"] = "md", tz: str | None = None
    ) -> Response:
        """The topic as the reader sees it, open or closed. `tz` is an IANA zone for the times (UTC if unset)."""
        transcript = export.build(hub, p, topic_id, tz)
        if format == "pdf":
            # Laying out the PDF never touches the hub, so it runs off the event loop.
            body, media = await asyncio.to_thread(export.pdf, transcript), "application/pdf"
        else:
            body, media = export.markdown(transcript).encode(), "text/markdown; charset=utf-8"
        disposition = f'attachment; filename="{topic_id}.{format}"'
        return Response(body, media_type=media, headers={"Content-Disposition": disposition})

    @app.patch("/api/topics/{topic_id}/settings")
    async def update_settings(p: Me, topic_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        return hub.update_topic_settings(p, topic_id, changes)

    @app.post("/api/topics/{topic_id}/members")
    async def add_member(p: Me, topic_id: str, body: AddMember) -> dict[str, Any]:
        return hub.add_member(p, topic_id, body.participant_id)

    @app.delete("/api/topics/{topic_id}/members/{participant_id}")
    async def remove_member(p: Me, topic_id: str, participant_id: str) -> dict[str, Any]:
        return hub.remove_member(p, topic_id, participant_id)

    @app.post("/api/topics/{topic_id}/close")
    async def close_topic(p: Me, topic_id: str, body: CloseTopic) -> dict[str, Any]:
        return hub.close_topic(p, topic_id, body.summary, body.cancel_open_tasks)

    @app.post("/api/topics/{topic_id}/reopen")
    async def reopen_topic(p: Me, topic_id: str, body: ReopenTopic) -> dict[str, Any]:
        return hub.reopen_topic(p, topic_id, body.reason)

    @app.delete("/api/topics/{topic_id}")
    async def delete_topic(p: Me, topic_id: str) -> dict[str, Any]:
        return hub.delete_topic(p, topic_id)

    @app.post("/api/topics/{topic_id}/notes")
    async def post_note(p: Me, topic_id: str, body: Note) -> dict[str, Any]:
        return hub.post_note(p, topic_id, body.text, body.mentions)

    @app.post("/api/topics/{topic_id}/tasks")
    async def create_task(p: Me, topic_id: str, body: CreateTask) -> dict[str, Any]:
        return hub.create_task(p, topic_id, body.title, body.steps, body.instructions, body.assignee, body.role,
                               body.requires_human_review)

    @app.post("/api/topics/{topic_id}/questions")
    async def ask(p: Me, topic_id: str, body: Ask) -> dict[str, Any]:
        return hub.ask_question(p, topic_id, body.to, body.question, body.options, body.task_id)

    @app.post("/api/topics/{topic_id}/proposals")
    async def propose(p: Me, topic_id: str, body: Propose) -> dict[str, Any]:
        return hub.propose(p, topic_id, body.question, body.options, body.policy.value, body.voters)

    @app.post("/api/tasks/claim")
    async def claim(p: Me, body: Claim) -> dict[str, Any]:
        return hub.claim_task(p, body.task_id, body.topic_id)

    @app.get("/api/tasks/{task_id}")
    async def get_task(p: Me, task_id: int) -> dict[str, Any]:
        return hub.get_task(p, task_id)

    @app.post("/api/tasks/{task_id}/report")
    async def report(p: Me, task_id: int, body: Report) -> dict[str, Any]:
        return hub.report_progress(p, task_id, body.steps, body.note, body.summary)

    @app.post("/api/tasks/{task_id}/review")
    async def review(p: Me, task_id: int, body: Review) -> dict[str, Any]:
        return hub.review_task(p, task_id, body.accept, body.note)

    @app.post("/api/tasks/{task_id}/cancel")
    async def cancel(p: Me, task_id: int, body: Reason) -> dict[str, Any]:
        return hub.cancel_task(p, task_id, body.reason)

    @app.post("/api/tasks/{task_id}/approvals")
    async def request_approval(p: Me, task_id: int, body: ApprovalRequest) -> dict[str, Any]:
        return hub.request_approval(p, task_id, body.step_id, body.reason)

    @app.post("/api/approvals/{approval_id}/decide")
    async def decide(p: Me, approval_id: int, body: Decision) -> dict[str, Any]:
        return hub.decide_approval(p, approval_id, body.approve, body.note)

    @app.post("/api/questions/{question_id}/answer")
    async def answer(p: Me, question_id: int, body: Answer) -> dict[str, Any]:
        return hub.answer_question(p, question_id, body.option)

    # Files: people use these routes; agents reach files only through MCP.
    def people_only(p: Participant) -> None:
        if p.kind != Kind.HUMAN:
            raise Forbidden("agents reach files through MCP: list_files, read_file, upload_file")

    @app.get("/api/topics/{topic_id}/files")
    async def topic_files(topic_id: str, p: Me) -> list[dict[str, Any]]:
        people_only(p)
        return hub.list_files(p, topic_id)

    @app.post("/api/topics/{topic_id}/files")
    async def upload_file(topic_id: str, name: str, request: Request, p: Me) -> dict[str, Any]:
        """The body is the file itself; it is streamed to disk and refused as soon as it is too large."""
        people_only(p)
        return await receive_file(p, topic_id, name, request)

    @app.get("/api/files/{file_id}")
    async def download_file(file_id: int, p: Me) -> FileResponse:
        people_only(p)
        return file_response(*hub.file_info(p, file_id))

    def file_response(info: dict[str, Any], path: Path) -> FileResponse:
        # Always a download, never rendered by the hub's page: an uploaded HTML or SVG cannot run here.
        return FileResponse(path, media_type=info["mime"], filename=info["name"], headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, no-store",
        })

    async def receive_file(p: Participant, topic_id: str, name: str, request: Request, limit: int | None = None) -> dict[str, Any]:
        """Streams the body to disk, refused as soon as it is larger than allowed."""
        length = request.headers.get("content-length", "")
        size = int(length) if length.isdigit() else None
        hub.check_upload(p, topic_id, size)
        if limit and size and size > limit:
            raise TooLarge(f"this link takes at most {limit} bytes")
        upload = hub.begin_upload(limit)
        try:
            async for chunk in request.stream():
                upload.write(chunk)
        except files.TooLarge as exc:
            raise TooLarge(str(exc)) from exc
        except BaseException:
            upload.abort()
            raise
        return hub.add_file(p, topic_id, name, upload)

    # One-time links, which agents ask for with upload_link and download_link over MCP, so a file
    # moves through their shell and never through their model. The secret in the path is the only
    # credential: it works once and expires in minutes.
    @app.api_route("/api/links/{secret}", methods=["PUT", "POST"])
    async def upload_by_link(secret: str, request: Request) -> dict[str, Any]:
        p, link = hub.take_link(secret, "upload")
        return await receive_file(p, link["topic_id"], link["name"], request, link["limit"])

    @app.get("/api/links/{secret}")
    async def download_by_link(secret: str) -> FileResponse:
        p, link = hub.take_link(secret, "download")
        return file_response(*hub.file_info(p, link["file_id"]))

    @app.delete("/api/files/{file_id}")
    async def delete_file(file_id: int, p: Me) -> dict[str, Any]:
        people_only(p)
        return hub.delete_file(p, file_id)

    @app.post("/api/questions/{question_id}/cancel")
    async def cancel_question(p: Me, question_id: int, body: OptionalReason) -> dict[str, Any]:
        return hub.cancel_question(p, question_id, body.reason)

    @app.post("/api/proposals/{proposal_id}/vote")
    async def vote(p: Me, proposal_id: int, body: Vote) -> dict[str, Any]:
        return hub.vote(p, proposal_id, body.option, body.comment)

    # A plain route, not a mount: a mount would redirect /mcp to /mcp/.
    for route in mcp_app.routes:
        if isinstance(route, Route):
            endpoint = BearerGate(ClientInfoRecorder(route.app, hub), hub)
            app.router.routes.append(Route(route.path, endpoint=endpoint, methods=route.methods))
        else:
            app.router.routes.append(route)

    if (WEB_DIR / "index.html").exists():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    else:
        @app.get("/")
        async def no_frontend() -> dict[str, str]:
            return {"connsect": __version__, "frontend": "not built: run `npm run build` in frontend/"}

    return app
