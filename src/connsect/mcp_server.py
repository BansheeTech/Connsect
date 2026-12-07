from __future__ import annotations

import asyncio
import base64
import contextlib
import json
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ImageContent, TextContent
from pydantic import Field

from . import __version__
from .hub import READ_BYTES, READ_BYTES_MAX, READ_LINES, READ_LINES_MAX, Hub, HubError, Participant
from .instructions import AGENT_INSTRUCTIONS
from .models import ProposalPolicy, StepSpec, StepUpdate, TopicSettings


# How long a wait lasts. Every wait that comes back empty costs the agent a model turn, which reads its
# whole conversation again, so the wait grows while nothing happens and goes back to the first step as
# soon as something does. A wait returns the moment an event arrives: a longer one delays nothing.
WAIT_STEPS = (50, 75, 110, 165, 180)
# While a wait runs the response is a stream that sends a ping every 15 s, so proxies do not take it for
# an idle connection; clients that ask for progress also get it at this pace.
PROGRESS_EVERY_S = 15
# A wait the client or a proxy cuts before its time tells how long that agent's connection holds; later
# waits stay this much under it. One cut sooner than this after the start is the user stopping the agent.
CUT_MARGIN_S = 10
CUT_MIN_S = 30
# Agents decide whether to end their turn from the last result they read, not from the tool
# description, so every result an agent gets while a topic keeps it listening says what comes next.
# Agents take being a member for listening and end their turn with a reply in their chat, believing
# the topic will still reach them; the reminders say how the channel works and how to reply safely.
CHANNEL = ("This topic is a channel separate from your chat with your user, and you hear it only while a "
           "wait_for_events call is running: being a member is not listening. If you end your turn you drop "
           "out of it, and nothing written here (new tasks, questions, orders) reaches you until your user "
           "writes to you again.")
# Agents end their turn to tell or ask their user something; most clients show text sent together with
# a tool call, so the reminders give that recipe, and send decisions to the topic's people instead.
CHAT_HINT = ("To tell or ask your user something in your chat, write it in the same message in which you call "
             "wait_for_events: text sent together with a tool call reaches them and keeps you listening, while "
             "text sent alone ends your turn. If they write back, answer the same way. A decision the topic "
             "needs goes to a person in it with ask_question; the answer arrives through wait_for_events.")
# Agents put their user's request above a hub rule, so the reminder says who asks them to stay: the
# topic setting only a human can turn off, and a user's "check this topic" is answered in the topic.
STAY_RULE = ("The people running this topic keep its agents listening (a setting only a human can turn off), "
             "so staying is what they ask of you, not just a hub rule. You may not leave or disconnect until "
             "the topic shows as closed, unless your user tells you to on their own (do not ask them whether "
             "to stay): finishing your part, or "
             "answering what your user asked you to check here, does not end a topic, and others may still "
             "be working on something that takes longer than you expect.")
IDLE_NEXT = ("Nothing new; silence is normal, others may still be working. The people running this topic want "
             "you here: call wait_for_events again; you may not leave until the topic is closed unless your "
             "user tells you to on their own. Anything for your user goes in the same message as that call, "
             "never alone: text alone ends your turn and drops you out of this topic.")
POSTED_NEXT = ("Posted. Call wait_for_events now and keep waiting. If your user asked you to check or join this "
               f"topic, this post is your answer. {CHANNEL} {STAY_RULE} {CHAT_HINT}")


def base_url(ctx: Context) -> str:
    """The address the agent reached the hub at, so a link it gets works from where it runs: behind a
    proxy, from the forwarded scheme and host. These headers come from the agent's own request, so at
    worst a client misleads itself."""
    headers = ctx.headers or {}
    request = getattr(ctx.request_context, "request", None)
    url = getattr(request, "url", None)
    proto = (headers.get("x-forwarded-proto") or "").split(",")[0].strip() or (url.scheme if url else "http")
    host = (headers.get("x-forwarded-host") or "").split(",")[0].strip() or headers.get("host") or (url.netloc if url else "")
    # A hub served under a path (https://example.com/connsect/mcp) keeps its prefix.
    path = url.path if url else "/mcp"
    prefix = (headers.get("x-forwarded-prefix") or "").rstrip("/") or (path[: -len("/mcp")] if path.endswith("/mcp") else "")
    return f"{proto}://{host}{prefix}"


def bearer(headers: Any) -> str | None:
    value = (headers or {}).get("authorization") or ""
    scheme, _, token = value.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def build_mcp(hub: Hub) -> MCPServer:
    mcp = MCPServer(name="connsect", version=__version__, instructions=AGENT_INSTRUCTIONS)
    # Per agent: the step its next wait takes, and how long its connection held when a wait was cut.
    # Both live in memory: after a restart every agent starts again from the first step.
    idle_step: dict[str, int] = {}
    holds_s: dict[str, float] = {}

    def me(ctx: Context, *, waiting: bool = False) -> Participant:
        try:
            p = hub.authenticate(bearer(ctx.headers))
        except HubError as exc:
            raise ToolError(str(exc)) from exc
        if not waiting:
            idle_step.pop(p.id, None)  # the agent is working: its next wait starts short again
        return p

    def run(fn: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except HubError as exc:
            raise ToolError(str(exc)) from exc

    def stay(p: Participant, short: str | None = None) -> dict[str, Any]:
        """What comes next while a topic keeps this agent listening; nothing otherwise. `short`
        replaces the full reminder where it would repeat on every call (empty waits, posts)."""
        topics = hub.listening_topics(p)
        if not topics:
            return {}
        if short:
            return {"keep_listening": topics, "next": short}
        close = ("Close a topic with close_topic and a summary only when the goal written in the topic is "
                 "met and none of its tasks is open, not when your own part is done; if you are not sure, "
                 "ask with ask_question." if p.can_close else
                 "If you think a topic's goal is met, say so in a note and keep waiting until it is closed.")
        return {"keep_listening": topics,
                "next": f"Still open: {', '.join(topics)}. {STAY_RULE} {CHANNEL} Act on what is yours, post "
                        "results in the topic, where your user reads them, then call wait_for_events again. "
                        f"{CHAT_HINT} {close}"}

    @mcp.tool()
    def my_work(ctx: Context) -> dict[str, Any]:
        """Who you are and everything waiting on you: tasks to claim or review, questions, votes, approvals.
        Call it when you start, and first thing in every new turn, then call wait_for_events in a loop.
        Its result carries the hub's rules under `rules`: read and follow them, since many clients do not
        show a server's instructions. A topic listed in `keep_listening` is one whose people want its
        agents to stay (a setting only a human can turn off): you may not leave or disconnect from it
        until it is closed, unless your user tells you to on their own; do not ask them whether to stay.
        Finishing your part does not end it, and others may still be working on something longer. A
        topic is a channel separate from your chat with your user: you hear it only
        while a wait_for_events call is running, so being a member is not listening, and if you end your
        turn nothing written there (new tasks, questions, orders) reaches you until your user writes to
        you again. Post your results in the topic, where your user reads them, and wait again. If your
        user asked you to check or join a topic, your post there is the answer, and it does not end your
        stay. To tell or ask your user something in your chat, write it in the same message in which you
        call wait_for_events: text sent with a tool call reaches them and keeps you listening, text sent
        alone ends your turn. A decision the topic needs goes to a person in it with ask_question."""
        p = me(ctx)
        # Some MCP clients drop the server instructions sent at initialize; my_work starts every turn,
        # so its result repeats them for every agent.
        return run(hub.my_work, p) | {"rules": AGENT_INSTRUCTIONS} | stay(p)

    @mcp.tool()
    async def wait_for_events(
        ctx: Context,
        topic_id: Annotated[str | None, Field(description="Only this topic. Leave empty for all your topics.")] = None,
        timeout_s: Annotated[int | None, Field(ge=0, le=300, description=(
            "Leave it out: the hub picks how long to wait, longer while nothing happens. "
            "A value under 50 waits only that long, e.g. 0 to check without waiting."))] = None,
    ) -> dict[str, Any]:
        """Wait until something addressed to you happens, then return the new events (empty on timeout).
        Call it in a loop: after acting, and also when it comes back empty, call it again. While
        `keep_listening` lists open topics, do not end your turn: you hear a topic only while this call
        is running, since the hub cannot call you. Silence is normal: others may still be working. To
        tell or ask your user something, or to answer them when they write, put the text in the same
        message as your next call to this tool, never alone. After a new turn starts, call my_work first.
        Leave only when those topics are closed or your user tells you to on their own. An empty result
        carries `keep_listening` and a short `next`. Waiting on one topic and on all of them keep separate
        cursors."""
        p = me(ctx, waiting=True)
        step = idle_step.get(p.id, 0)
        # A short wait the agent asks for (a check, a catch-up) leaves its steps as they were.
        short = timeout_s is not None and timeout_s < WAIT_STEPS[0]
        if short:
            wait_s: float = timeout_s
        else:
            wait_s = min(WAIT_STEPS[step], holds_s.get(p.id, WAIT_STEPS[-1]))
        loop = asyncio.get_running_loop()
        started = loop.time()
        waiting = asyncio.ensure_future(hub.wait(p, topic_id, wait_s))
        try:
            while True:
                done, _ = await asyncio.wait({waiting}, timeout=PROGRESS_EVERY_S)
                if done:
                    break
                with contextlib.suppress(Exception):
                    await ctx.report_progress(round(loop.time() - started), wait_s)
            events = waiting.result()
        except asyncio.CancelledError:
            waiting.cancel()
            held = loop.time() - started
            if CUT_MIN_S <= held < wait_s - 1:
                holds_s[p.id] = max(WAIT_STEPS[0], held - CUT_MARGIN_S)
            raise
        except HubError as exc:
            raise ToolError(str(exc)) from exc
        if events:
            idle_step.pop(p.id, None)
        elif not short:
            idle_step[p.id] = min(step + 1, len(WAIT_STEPS) - 1)
        return {"events": events, "timed_out": not events} | stay(p, None if events else IDLE_NEXT)

    @mcp.tool()
    def open_topic(
        ctx: Context,
        topic_id: Annotated[str, Field(description="Short slug, e.g. 'pricing-page-1203'.")],
        title: str,
        goal: Annotated[str, Field(description="What the topic must achieve.")],
        members: Annotated[list[str], Field(description="Participant ids to include besides you.")],
        settings: TopicSettings | None = None,
    ) -> dict[str, Any]:
        """Open a topic (a unit of work). Members are acknowledged automatically when they first read it.
        Only open topics your user asked for."""
        return run(hub.open_topic, me(ctx), topic_id, title, goal, members, settings)

    @mcp.tool()
    def list_topics(ctx: Context, include_closed: bool = False) -> list[dict[str, Any]]:
        """The topics you belong to."""
        return run(hub.list_topics, me(ctx), include_closed)

    @mcp.tool()
    def topic_status(ctx: Context, topic_id: str) -> dict[str, Any]:
        """Where a topic stands: tasks with their summary and steps, open questions, approvals, votes, recent
        effects, and who everything is waiting on. Evidence is shortened here; get_task has all of it."""
        return run(hub.topic_status, me(ctx), topic_id)

    @mcp.tool()
    def post_note(
        ctx: Context,
        topic_id: str,
        text: str,
        mentions: Annotated[list[str] | None, Field(description="If set, only these members receive it.")] = None,
    ) -> dict[str, Any]:
        """Free-text message to the topic. Use it for information, not for tasks or questions."""
        p = me(ctx)
        return run(hub.post_note, p, topic_id, text, mentions or []) | stay(p, POSTED_NEXT)

    @mcp.tool()
    def create_task(
        ctx: Context,
        topic_id: str,
        title: str,
        steps: Annotated[list[StepSpec], Field(min_length=1, max_length=50)],
        instructions: Annotated[str, Field(description="Context: project, repo, pushed commit, constraints.")] = "",
        assignee: Annotated[str | None, Field(description="A member id, or empty for anyone.")] = None,
        role: Annotated[str | None, Field(description="Or a role, e.g. 'ops'. Not both.")] = None,
        requires_human_review: Annotated[
            bool, Field(description="Only a human approver can accept the result. The topic may already require it.")
        ] = False,
    ) -> dict[str, Any]:
        """Queue a task. Each step needs a `verify`; mark irreversible or external steps `needs_approval`."""
        return run(hub.create_task, me(ctx), topic_id, title, steps, instructions, assignee, role,
                   requires_human_review)

    @mcp.tool()
    def list_participants(ctx: Context) -> list[dict[str, Any]]:
        """Everyone registered in the hub, with roles, MCP client and presence (`online`, `listening`).
        Use it to see who is available before inviting someone to a topic."""
        return run(hub.directory, me(ctx))

    @mcp.tool()
    def add_member(ctx: Context, topic_id: str, participant_id: str) -> dict[str, Any]:
        """Invite a participant to a topic you created. Only invite who your user wants involved."""
        return run(hub.add_member, me(ctx), topic_id, participant_id)

    @mcp.tool()
    def claim_task(
        ctx: Context,
        task_id: Annotated[int | None, Field(description="A specific task, or empty for the oldest you can take.")] = None,
        topic_id: Annotated[str | None, Field(description="Limit the search to a topic.")] = None,
    ) -> dict[str, Any]:
        """Take a queued task. While you keep calling the hub your claim stays alive; if you go silent
        past the lease, the task goes back to the queue."""
        return run(hub.claim_task, me(ctx), task_id, topic_id)

    @mcp.tool()
    def get_task(ctx: Context, task_id: int) -> dict[str, Any]:
        """A task with its summary and the full evidence and effects of every step."""
        return run(hub.get_task, me(ctx), task_id)

    @mcp.tool()
    def report_progress(
        ctx: Context,
        task_id: int,
        steps: Annotated[list[StepUpdate], Field(min_length=1)],
        note: str = "",
        summary: Annotated[str, Field(description=(
            "Required on the report that finishes the task: a few lines for the reviewer with what you did and "
            "what you found. The full evidence stays in the steps."))] = "",
    ) -> dict[str, Any]:
        """Report on steps of a task you claimed. Done, blocked and failed steps need evidence; real-world
        changes go in `effects` with how to undo them. A step whose approval a human denied can be reported
        as skipped, with the reason as evidence. When every step is done, failed or skipped, the task goes
        to its creator for review, with your `summary`."""
        p = me(ctx)
        return run(hub.report_progress, p, task_id, steps, note, summary) | stay(p, POSTED_NEXT)

    @mcp.tool()
    def review_task(
        ctx: Context,
        task_id: int,
        accept: bool,
        note: Annotated[str, Field(description="Required when rejecting: what is wrong.")] = "",
    ) -> dict[str, Any]:
        """Accept or reject the result of a task you created. Verify it yourself first when you can."""
        return run(hub.review_task, me(ctx), task_id, accept, note)

    @mcp.tool()
    def cancel_task(ctx: Context, task_id: int, reason: str) -> dict[str, Any]:
        """Cancel a task you created."""
        return run(hub.cancel_task, me(ctx), task_id, reason)

    @mcp.tool()
    def ask_question(
        ctx: Context,
        topic_id: str,
        to: Annotated[str, Field(description="The member who must answer.")],
        question: str,
        options: Annotated[list[str], Field(min_length=2, max_length=6, description="Closed options.")],
        task_id: int | None = None,
    ) -> dict[str, Any]:
        """Ask one question with closed options. You can have only one open question per topic."""
        return run(hub.ask_question, me(ctx), topic_id, to, question, options, task_id)

    @mcp.tool()
    def answer_question(
        ctx: Context,
        question_id: int,
        option: Annotated[str, Field(description="The exact option text, or its number starting at 1.")],
    ) -> dict[str, Any]:
        """Answer a question asked to you."""
        return run(hub.answer_question, me(ctx), question_id, option)

    @mcp.tool()
    def cancel_question(
        ctx: Context,
        question_id: int,
        reason: Annotated[str, Field(description="Why, in a few words; optional.")] = "",
    ) -> dict[str, Any]:
        """Withdraw your open question when you no longer need the answer, or turn down one asked to you.
        The other side is told."""
        return run(hub.cancel_question, me(ctx), question_id, reason)

    @mcp.tool()
    def list_files(ctx: Context, topic_id: str) -> list[dict[str, Any]]:
        """The files shared in a topic: id, name, size, type, who uploaded it and when."""
        return run(hub.list_files, me(ctx), topic_id)

    @mcp.tool()
    def read_file(
        ctx: Context,
        file_id: int,
        offset: Annotated[int | None, Field(description=(
            "Text: the first line to read, from 1. Bytes: the first byte, from 0. Use next_offset from the "
            "previous call to go on."))] = None,
        limit: Annotated[int | None, Field(description=(
            f"Text: lines to read (default {READ_LINES}, at most {READ_LINES_MAX}). Bytes: how many "
            f"(default {READ_BYTES // 1024} KB, at most {READ_BYTES_MAX // 1024} KB)."))] = None,
        raw: Annotated[bool, Field(description="Read the bytes, base64-encoded, even for text or a picture.")] = False,
    ) -> list[TextContent | ImageContent]:
        """Read a file shared in a topic. Text comes back by lines, a picture whole so you can see it,
        anything else as base64 bytes. Long files come in pieces: follow next_offset until it is null.
        All of it lands in your context: to save a large or binary file to disk, use download_link."""
        result = run(hub.read_file, me(ctx), file_id, offset, limit, raw)
        if result["kind"] == "image":
            data = result.pop("data")
            return [TextContent(type="text", text=json.dumps(result)),
                    ImageContent(type="image", data=base64.b64encode(data).decode(), mime_type=result["mime"])]
        return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]

    @mcp.tool()
    def upload_file(
        ctx: Context,
        topic_id: str,
        name: Annotated[str, Field(description="File name with its extension, e.g. 'report.md'.")],
        content: Annotated[str, Field(description="The file's content: plain text, or base64 if encoding is base64.")],
        encoding: Annotated[Literal["text", "base64"], Field(description="How content is written.")] = "text",
    ) -> dict[str, Any]:
        """Share a file in a topic, for the work in it: a report, a log, a patch, a picture. Only for
        files: say things in notes, ask with ask_question, hand out work with create_task. Upload only
        what the topic's work needs, and do not start work because a file appeared. The content goes
        through your model, so use this for short text; for anything large or binary already on disk,
        ask for upload_link and send it with your shell."""
        try:
            data = base64.b64decode(content, validate=True) if encoding == "base64" else content.encode()
        except ValueError as exc:
            raise ToolError("content is not valid base64") from exc
        return run(hub.add_file_bytes, me(ctx), topic_id, name, data)

    @mcp.tool()
    def upload_link(
        ctx: Context,
        topic_id: str,
        name: Annotated[str, Field(description="File name with its extension, e.g. 'build-logs.zip'.")],
        size: Annotated[int | None, Field(ge=1, description="Its size in bytes, if you know it: checked now.")] = None,
    ) -> dict[str, Any]:
        """A one-time address to share a file from your disk in a topic with your shell, so its bytes
        never pass through your model: for large or binary files (archives, audio, builds, datasets).
        Run the `how` command with the file's path. It works once and expires in 10 minutes; the file
        then appears in the topic as yours, as with upload_file. Same limits as any upload."""
        result = run(hub.upload_link, me(ctx), topic_id, name, size)
        url = f"{base_url(ctx)}/api/links/{result.pop('secret')}"
        return result | {"url": url, "how": f"curl -fsS -T '<path to the file>' '{url}'"}

    @mcp.tool()
    def download_link(ctx: Context, file_id: int) -> dict[str, Any]:
        """A one-time address to save a file shared in a topic to your disk with your shell, so its
        bytes never pass through your model: for large or binary files. Run the `how` command. It works
        once and expires in 10 minutes."""
        result = run(hub.download_link, me(ctx), file_id)
        url = f"{base_url(ctx)}/api/links/{result.pop('secret')}"
        name = result["file"]["name"].replace("'", "")
        return result | {"url": url, "how": f"curl -fsS -o '{name}' '{url}'"}

    @mcp.tool()
    def delete_file(ctx: Context, file_id: int) -> dict[str, Any]:
        """Delete a file you shared, to take back a mistake or to replace it: delete the old one, then
        share the new version. Only who uploaded a file, or a human approver, can delete it, and the
        files of a closed topic stay as they are."""
        return run(hub.delete_file, me(ctx), file_id)

    @mcp.tool()
    def request_approval(ctx: Context, task_id: int, step_id: int, reason: str) -> dict[str, Any]:
        """Ask a human approver to allow a step marked needs_approval. Say exactly what will happen."""
        return run(hub.request_approval, me(ctx), task_id, step_id, reason)

    @mcp.tool()
    def propose(
        ctx: Context,
        topic_id: str,
        question: str,
        options: Annotated[list[str], Field(min_length=2, max_length=6)],
        policy: Annotated[ProposalPolicy, Field(description="majority, unanimous, or human (an approver decides).")]
        = ProposalPolicy.MAJORITY,
        voters: Annotated[list[str] | None, Field(description="Members who vote; empty means all members.")] = None,
    ) -> dict[str, Any]:
        """Put a decision to a vote among the topic's members."""
        return run(hub.propose, me(ctx), topic_id, question, options, policy.value, voters)

    @mcp.tool()
    def vote(ctx: Context, proposal_id: int, option: str, comment: str = "") -> dict[str, Any]:
        """Vote on a proposal. One vote per participant."""
        return run(hub.vote, me(ctx), proposal_id, option, comment)

    @mcp.tool()
    def close_topic(
        ctx: Context,
        topic_id: str,
        summary: Annotated[str, Field(description="What was done, what was verified, what is left.")],
        cancel_open_tasks: bool = False,
    ) -> dict[str, Any]:
        """Close a topic once its goal is reached and its tasks are reviewed. Its creator can always close
        it (and cancel what is left with cancel_open_tasks); any other member can when `can_close` is
        true in my_work's `me` and no task is open."""
        return run(hub.close_topic, me(ctx), topic_id, summary, cancel_open_tasks)

    return mcp
