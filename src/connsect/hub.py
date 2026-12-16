"""Every rule of the protocol. Public methods take the acting Participant first and run
synchronously (SQLite calls are short); only `wait` awaits. REST routes call them on the event loop
and MCP tools from worker threads, so every statement holds the hub's lock (see store.SerialConnection)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import secrets
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import files, store
from .models import (
    OPEN_TASK_STATUSES,
    SLUG,
    STEP_CLOSED,
    Kind,
    ProposalPolicy,
    StepSpec,
    StepStatus,
    StepUpdate,
    TaskStatus,
    TopicSettings,
    TopicStatus,
)

SYSTEM_ACTOR = "hub"
MAX_WAIT_S = 300
SWEEP_EVERY_S = 5.0
SESSION_TTL_S = 30 * 86400
ONLINE_WINDOW_S = 120.0
LISTEN_GRACE_S = 60.0  # between two waits an agent still counts as listening
SUMMARY_MAX = 600
EVIDENCE_PREVIEW = 160
ICON_COLORS = 10  # must match HUES in frontend/src/identity.ts
# How long a one-time link to send or fetch a file stays valid.
LINK_TTL_S = 10 * 60
# What read_file returns at most per call, so a file never floods an agent's context.
READ_LINES = 400
READ_LINES_MAX = 2000
READ_CHARS_MAX = 100_000
READ_BYTES = 256 * 1024
READ_BYTES_MAX = 1024 * 1024
READ_IMAGE_MAX = 4 * 1024 * 1024


class HubError(Exception):
    status = 400


class NotFound(HubError):
    status = 404


class Forbidden(HubError):
    status = 403


class Conflict(HubError):
    status = 409


class TooLarge(HubError):
    status = 413


def iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _clip(text: str, limit: int = EVIDENCE_PREVIEW) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + " …"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _check_slug(value: str, what: str) -> None:
    if not re.fullmatch(SLUG, value or ""):
        raise HubError(f"{what} must be 2-63 chars of lowercase letters, digits and dashes: {value!r}")
    if value == SYSTEM_ACTOR:
        raise HubError(f"{what} {value!r} is reserved")


def _signal(event: asyncio.Event, loop: asyncio.AbstractEventLoop) -> None:
    """Sets the event now when called on its own loop, and hands it to that loop from any other thread."""
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        event.set()
    elif not loop.is_closed():
        with suppress(RuntimeError):  # the loop closed in between: nobody is waiting any more
            loop.call_soon_threadsafe(event.set)


def _clean_roles(roles: Iterable[str]) -> list[str]:
    cleaned = sorted({r.strip().lower() for r in roles if r.strip()})
    for r in cleaned:
        _check_slug(r, "role")
    return cleaned


def _check_options(options: list[str]) -> list[str]:
    cleaned = [o.strip() for o in options]
    if not 2 <= len(cleaned) <= 6:
        raise HubError("give between 2 and 6 options")
    if any(not o for o in cleaned) or len(set(cleaned)) != len(cleaned):
        raise HubError("options must be non-empty and different from each other")
    return cleaned


def _pick_option(options: list[str], choice: str) -> str:
    choice = choice.strip()
    if choice in options:
        return choice
    if choice.isdigit() and 1 <= int(choice) <= len(options):
        return options[int(choice) - 1]
    raise HubError(f"not one of the options {options}; answer with the exact text or its number")


def _settle(policy: ProposalPolicy, voters: list[str], votes: dict[str, str]) -> tuple[str, str | None]:
    """Status and outcome of a proposal from its voters' votes. Run on every vote and whenever the
    voters change, since losing a voter can settle it too. Only an approver's vote decides a 'human'
    proposal, so it stays open here."""
    if policy == ProposalPolicy.HUMAN:
        return "open", None
    tally = Counter(choice for voter, choice in votes.items() if voter in voters)
    everyone = all(v in votes for v in voters)
    if policy == ProposalPolicy.MAJORITY:
        if tally:
            top, count = tally.most_common(1)[0]
            if count * 2 > len(voters):
                return "decided", top
        return ("no_consensus", None) if everyone else ("open", None)
    if len(tally) > 1:
        return "no_consensus", None
    if everyone:
        return ("decided", next(iter(tally))) if tally else ("no_consensus", None)
    return "open", None


@dataclass(frozen=True)
class Participant:
    id: str
    kind: Kind
    display_name: str
    roles: tuple[str, ...]
    can_approve: bool
    client: str | None = None
    icon: dict[str, Any] | None = None
    can_close: bool = True

    @property
    def is_approver(self) -> bool:
        return self.kind == Kind.HUMAN and self.can_approve

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "display_name": self.display_name,
            "roles": list(self.roles),
            "can_approve": self.can_approve,
            "can_close": self.can_close,
            "client": self.client,
            "icon": self.icon,
        }


class Hub:
    def __init__(
        self,
        db_path: str = ":memory:",
        clock: Callable[[], float] = time.time,
        *,
        files_dir: str | None = None,
        max_file_bytes: int = files.DEFAULT_MAX_FILE_BYTES,
        files_quota_bytes: int = files.DEFAULT_QUOTA_BYTES,
    ):
        self._lock = threading.RLock()
        self.db = store.SerialConnection(store.connect(db_path), self._lock)
        self.clock = clock
        # Shared files sit next to the database (connsect.db -> connsect-files/), in the same volume.
        if files_dir is None:
            if db_path == ":memory:":
                files_dir = tempfile.mkdtemp(prefix="connsect-files-")
            else:
                db = Path(db_path).resolve()
                files_dir = str(db.with_name(f"{db.stem}-files"))
        self.files = files.FileStore(files_dir)
        self.max_file_bytes = max_file_bytes
        self.files_quota_bytes = files_quota_bytes
        # One-time file links, by the hash of their secret. In memory: they live minutes, and a restart
        # only means asking for a new one.
        self._links: dict[str, dict[str, Any]] = {}
        self._depth = 0
        self._new_events: list[dict[str, Any]] = []
        # Each wait's signal with the loop it waits on: events also come from MCP tools, which run in
        # worker threads, and an asyncio.Event may only be set from its own loop.
        self._waiters: dict[asyncio.Event, asyncio.AbstractEventLoop] = {}
        self._waiting: Counter[str] = Counter()
        self._waited: dict[str, float] = {}

    @contextmanager
    def _tx(self) -> Iterator[None]:
        with self._lock:
            outer = self._depth == 0
            if outer:
                self.db.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if outer:
                    self.db.execute("ROLLBACK")
                    self._new_events.clear()
                raise
            self._depth -= 1
            if outer:
                self.db.execute("COMMIT")
                events, self._new_events = self._new_events, []
                self._after_commit(events)

    def _emit(
        self,
        topic_id: str | None,
        type_: str,
        actor: str,
        data: dict[str, Any],
        audience: Iterable[str] = (),
    ) -> None:
        assert self._depth > 0, "events are only emitted inside a transaction"
        aud = sorted(set(audience))
        now = self.clock()
        cur = self.db.execute(
            "INSERT INTO events (topic_id, type, actor, audience, data, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (topic_id, type_, actor, store.dumps(aud), store.dumps(data), now),
        )
        self._new_events.append(
            {"seq": cur.lastrowid, "topic_id": topic_id, "type": type_, "actor": actor,
             "audience": aud, "data": data, "created_at": now}
        )

    def _after_commit(self, events: list[dict[str, Any]]) -> None:
        if not events:
            return
        for waiter, loop in list(self._waiters.items()):
            _signal(waiter, loop)

    def _public_event(self, event: dict[str, Any]) -> dict[str, Any]:
        """`actor_name` lets agents address people by name rather than by id."""
        row = self.db.execute("SELECT display_name FROM participants WHERE id = ?", (event["actor"],)).fetchone()
        return {
            "seq": event["seq"],
            "topic": event["topic_id"],
            "type": event["type"],
            "actor": event["actor"],
            "actor_name": row["display_name"] if row else event["actor"],
            "at": iso(event["created_at"]),
            "data": event["data"],
        }

    def add_participant(
        self,
        participant_id: str,
        kind: str,
        display_name: str | None = None,
        roles: Iterable[str] = (),
        can_approve: bool = False,
        can_close: bool = True,
    ) -> tuple[Participant, str]:
        _check_slug(participant_id, "participant id")
        kind_ = Kind(kind)
        if can_approve and kind_ != Kind.HUMAN:
            raise HubError("only humans can approve")
        roles_ = _clean_roles(roles)
        token = "cs_" + secrets.token_urlsafe(32)
        with self._tx():
            if self._participant(participant_id):
                raise Conflict(f"participant {participant_id!r} already exists")
            self.db.execute(
                "INSERT INTO participants"
                " (id, kind, display_name, roles, can_approve, can_close, token_hash, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (participant_id, kind_.value, display_name or participant_id, store.dumps(roles_),
                 int(can_approve), int(can_close), hash_token(token), self.clock()),
            )
        participant = self._participant(participant_id)
        assert participant is not None
        return participant, token

    def rotate_token(self, participant_id: str) -> str:
        token = "cs_" + secrets.token_urlsafe(32)
        with self._tx():
            cur = self.db.execute("UPDATE participants SET token_hash = ? WHERE id = ?", (hash_token(token), participant_id))
            if cur.rowcount == 0:
                raise NotFound(f"no participant {participant_id!r}")
        return token

    def invite_agent(
        self, by: Participant, participant_id: str, display_name: str | None = None, roles: Iterable[str] = (),
        can_close: bool = True,
    ) -> tuple[Participant, str]:
        if not by.is_approver:
            raise Forbidden("only a human approver can add agents")
        return self.add_participant(participant_id, Kind.AGENT.value, display_name, roles, can_close=can_close)

    def set_capabilities(
        self, by: Participant, participant_id: str, roles: Iterable[str] | None = None, can_close: bool | None = None
    ) -> Participant:
        """An approver changes what an agent may do while it works: its roles route tasks to it, and
        `can_close` lets it close the topics it belongs to."""
        target = self._participant(participant_id)
        if target is None:
            raise NotFound(f"no participant {participant_id!r}")
        if not by.is_approver or target.kind != Kind.AGENT:
            raise Forbidden("only a human approver can change an agent's roles and permissions")
        with self._tx():
            if roles is not None:
                self.db.execute(
                    "UPDATE participants SET roles = ? WHERE id = ?", (store.dumps(_clean_roles(roles)), participant_id)
                )
            if can_close is not None:
                self.db.execute("UPDATE participants SET can_close = ? WHERE id = ?", (int(can_close), participant_id))
        updated = self._participant(participant_id)
        assert updated is not None
        return updated

    def reset_agent_token(self, by: Participant, participant_id: str) -> str:
        """Agents only: people's tokens are reset from the command line, so no approver can take over
        another person."""
        if not by.is_approver:
            raise Forbidden("only a human approver can reset an agent's token")
        target = self._participant(participant_id)
        if target is None:
            raise NotFound(f"no participant {participant_id!r}")
        if target.kind != Kind.AGENT:
            raise Forbidden("a person's token is reset from the command line: connsect participant rotate-token")
        return self.rotate_token(participant_id)

    def delete_agent(self, by: Participant, participant_id: str) -> None:
        """What the agent wrote stays in the history under its id, which is free to be registered again."""
        if not by.is_approver:
            raise Forbidden("only a human approver can remove agents")
        target = self._participant(participant_id)
        if target is None:
            raise NotFound(f"no participant {participant_id!r}")
        if target.kind != Kind.AGENT:
            raise Forbidden("only agents are removed from the web; people are managed from the command line")
        with self._tx():
            for r in self.db.execute(
                "SELECT t.id, t.status FROM topics t JOIN topic_members m ON m.topic_id = t.id WHERE m.participant_id = ?",
                (participant_id,),
            ).fetchall():
                if r["status"] == TopicStatus.CLOSED.value:
                    self.db.execute(
                        "DELETE FROM topic_members WHERE topic_id = ? AND participant_id = ?", (r["id"], participant_id)
                    )
                else:
                    self._detach(r["id"], participant_id, by.id)
            for table in ("sessions", "cursors"):
                self.db.execute(f"DELETE FROM {table} WHERE participant_id = ?", (participant_id,))
            self.db.execute("DELETE FROM participants WHERE id = ?", (participant_id,))

    def _editable(self, by: Participant, participant_id: str, what: str) -> Participant:
        target = self._participant(participant_id)
        if target is None:
            raise NotFound(f"no participant {participant_id!r}")
        if by.id != participant_id and not (by.is_approver and target.kind == Kind.AGENT):
            raise Forbidden(f"you can change your own {what}, and a human approver can change an agent's")
        return target

    def set_display_name(self, by: Participant, participant_id: str, name: str) -> Participant:
        self._editable(by, participant_id, "name")
        name = " ".join(name.split())
        if not 0 < len(name) <= 60:
            raise HubError("a name is 1 to 60 characters")
        with self._tx():
            self.db.execute("UPDATE participants SET display_name = ? WHERE id = ?", (name, participant_id))
        updated = self._participant(participant_id)
        assert updated is not None
        return updated

    def set_icon(self, by: Participant, participant_id: str, seed: str | None, color: int | None) -> Participant:
        self._editable(by, participant_id, "icon")
        if seed is not None and not (0 < len(seed) <= 40):
            raise HubError("seed must be 1 to 40 characters")
        if color is not None and not (0 <= color < ICON_COLORS):
            raise HubError(f"color must be between 0 and {ICON_COLORS - 1}")
        icon = {k: v for k, v in {"seed": seed, "color": color}.items() if v is not None}
        with self._tx():
            self.db.execute(
                "UPDATE participants SET icon = ? WHERE id = ?", (store.dumps(icon) if icon else None, participant_id)
            )
        updated = self._participant(participant_id)
        assert updated is not None
        return updated

    def list_participants(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM participants ORDER BY id").fetchall()
        return [self._row_participant(r).public() | self._presence(r["id"], r["last_seen_at"]) for r in rows]

    def _presence(self, participant_id: str, last_seen_at: float | None) -> dict[str, Any]:
        """`listening`: waiting for events right now. `online`: listening, or called the hub recently.
        `listened_at`: when its last wait ended (now while it waits; unknown since the hub started)."""
        now = self.clock()
        waiting = self._waiting[participant_id] > 0
        waited = now if waiting else self._waited.get(participant_id)
        listening = waited is not None and now - waited < LISTEN_GRACE_S
        online = listening or (last_seen_at is not None and now - last_seen_at < ONLINE_WINDOW_S)
        return {"last_seen": iso(last_seen_at), "online": online, "listening": listening, "listened_at": iso(waited)}

    def record_client(self, participant_id: str, client: str) -> None:
        client = client.strip()[:120]
        if not client:
            return
        with self._tx():
            self.db.execute(
                "UPDATE participants SET client = ? WHERE id = ? AND (client IS NULL OR client != ?)",
                (client, participant_id, client),
            )

    def token_participant_id(self, token: str | None) -> str | None:
        """Whose token this is, without counting as a heartbeat: for checks made before any call."""
        if not token:
            return None
        row = self.db.execute("SELECT id FROM participants WHERE token_hash = ?", (hash_token(token),)).fetchone()
        return row["id"] if row else None

    def authenticate(self, token: str | None) -> Participant:
        """Every authenticated call counts as a heartbeat."""
        if not token:
            raise Forbidden("missing bearer token")
        row = self.db.execute("SELECT * FROM participants WHERE token_hash = ?", (hash_token(token),)).fetchone()
        if row is None:
            raise Forbidden("invalid token")
        participant = self._row_participant(row)
        self._touch(participant)
        return participant

    def create_session(self, token: str | None, ttl_s: float = SESSION_TTL_S) -> tuple[Participant, str, float]:
        """Trade a human's token for a browser session, so the token never sits in the browser."""
        p = self.authenticate(token)
        if p.kind != Kind.HUMAN:
            raise Forbidden("browser sessions are for humans; agents use their token")
        secret = "css_" + secrets.token_urlsafe(32)
        now = self.clock()
        with self._tx():
            self.db.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            self.db.execute(
                "INSERT INTO sessions (secret_hash, participant_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (hash_token(secret), p.id, now, now + ttl_s),
            )
        return p, secret, now + ttl_s

    def authenticate_session(self, secret: str | None) -> Participant:
        if not secret:
            raise Forbidden("missing session")
        row = self.db.execute(
            "SELECT p.* FROM sessions s JOIN participants p ON p.id = s.participant_id"
            " WHERE s.secret_hash = ? AND s.expires_at > ?",
            (hash_token(secret), self.clock()),
        ).fetchone()
        if row is None:
            raise Forbidden("session expired or invalid; sign in again")
        participant = self._row_participant(row)
        self._touch(participant)
        return participant

    def end_session(self, secret: str | None) -> None:
        if secret:
            with self._tx():
                self.db.execute("DELETE FROM sessions WHERE secret_hash = ?", (hash_token(secret),))

    def directory(self, p: Participant) -> list[dict[str, Any]]:
        return self.list_participants()

    def _touch(self, p: Participant) -> None:
        now = self.clock()
        with self._tx():
            self.db.execute("UPDATE participants SET last_seen_at = ? WHERE id = ?", (now, p.id))
            self.db.execute(
                "UPDATE tasks SET lease_until = ? + (SELECT json_extract(settings, '$.lease_s') FROM topics"
                " WHERE topics.id = tasks.topic_id) WHERE claimed_by = ? AND status IN (?, ?)",
                (now, p.id, TaskStatus.IN_PROGRESS.value, TaskStatus.BLOCKED.value),
            )
            self.db.execute("UPDATE topic_members SET silent_notified = 0 WHERE participant_id = ?", (p.id,))

    @staticmethod
    def _row_participant(row: Any) -> Participant:
        return Participant(
            id=row["id"],
            kind=Kind(row["kind"]),
            display_name=row["display_name"],
            roles=tuple(store.loads(row["roles"])),
            can_approve=bool(row["can_approve"]),
            client=row["client"],
            icon=store.loads(row["icon"]) if row["icon"] else None,
            can_close=bool(row["can_close"]),
        )

    def listening_topics(self, p: Participant) -> list[str]:
        """Open topics this agent must not leave: they keep their members listening until closed."""
        if p.kind != Kind.AGENT:
            return []
        rows = self.db.execute(
            "SELECT t.id, t.settings FROM topics t JOIN topic_members m ON m.topic_id = t.id"
            " WHERE m.participant_id = ? AND t.status = ? ORDER BY t.created_at",
            (p.id, TopicStatus.OPEN.value),
        ).fetchall()
        return [r["id"] for r in rows if self._settings(r).keep_listening]

    def _participant(self, participant_id: str) -> Participant | None:
        row = self.db.execute("SELECT * FROM participants WHERE id = ?", (participant_id,)).fetchone()
        return None if row is None else self._row_participant(row)

    def _approvers(self) -> list[str]:
        rows = self.db.execute("SELECT id FROM participants WHERE kind = 'human' AND can_approve = 1").fetchall()
        return [r["id"] for r in rows]

    def first_run(self) -> bool:
        return not self._approvers()

    def _members(self, topic_id: str) -> list[str]:
        rows = self.db.execute(
            "SELECT participant_id FROM topic_members WHERE topic_id = ? ORDER BY participant_id", (topic_id,)
        ).fetchall()
        return [r["participant_id"] for r in rows]

    def _is_member(self, p: Participant, topic_id: str) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM topic_members WHERE topic_id = ? AND participant_id = ?", (topic_id, p.id)
        ).fetchone()
        return row is not None

    def _topic(self, p: Participant, topic_id: str) -> Any:
        row = self.db.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if row is None or not (p.is_approver or self._is_member(p, topic_id)):
            raise NotFound(f"no topic {topic_id!r} visible to you")
        return row

    def _writable_topic(self, p: Participant, topic_id: str) -> Any:
        row = self._topic(p, topic_id)
        if row["status"] == TopicStatus.CLOSED:
            raise Conflict(f"topic {topic_id!r} is closed")
        if row["status"] == TopicStatus.STALE and not p.is_approver:
            raise Conflict(f"topic {topic_id!r} is stale (max_duration passed); a human approver must extend or close it")
        return row

    @staticmethod
    def _settings(row: Any) -> TopicSettings:
        return TopicSettings.model_validate(store.loads(row["settings"]))

    def _count_message(self, p: Participant, topic: Any) -> None:
        """A message budget per agent and topic, so two agents cannot loop forever."""
        if p.kind != Kind.AGENT:
            return
        cap = self._settings(topic).max_messages_per_participant
        row = self.db.execute(
            "SELECT messages_sent FROM topic_members WHERE topic_id = ? AND participant_id = ?", (topic["id"], p.id)
        ).fetchone()
        sent = row["messages_sent"] if row else 0
        if sent >= cap:
            raise Forbidden(
                f"you reached the cap of {cap} messages in topic {topic['id']!r}; "
                "stop and ask a human approver to raise max_messages_per_participant"
            )
        self.db.execute(
            "UPDATE topic_members SET messages_sent = messages_sent + 1 WHERE topic_id = ? AND participant_id = ?",
            (topic["id"], p.id),
        )

    def _topic_view(self, row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "goal": row["goal"],
            "status": row["status"],
            "created_by": row["created_by"],
            "created_at": iso(row["created_at"]),
            "expires_at": iso(row["expires_at"]),
            "closed_at": iso(row["closed_at"]),
            "close_summary": row["close_summary"],
            "settings": self._settings(row).model_dump(),  # with defaults for keys added since it opened
            "members": self._members(row["id"]),
            "tasks": self._task_counts(row["id"]),
            "last_activity": iso(self.db.execute(
                "SELECT MAX(created_at) AS at FROM events WHERE topic_id = ?", (row["id"],)
            ).fetchone()["at"]),
        }

    def _task_counts(self, topic_id: str) -> dict[str, int]:
        counts = {r["status"]: r["n"] for r in self.db.execute(
            "SELECT status, COUNT(*) AS n FROM tasks WHERE topic_id = ? GROUP BY status", (topic_id,)
        )}
        return {"open": sum(counts.get(s.value, 0) for s in OPEN_TASK_STATUSES),
                "done": counts.get(TaskStatus.DONE.value, 0)}

    def open_topic(
        self,
        p: Participant,
        topic_id: str,
        title: str,
        goal: str = "",
        members: Iterable[str] = (),
        settings: TopicSettings | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        _check_slug(topic_id, "topic id")
        if not title.strip():
            raise HubError("a topic needs a title")
        settings_ = settings if isinstance(settings, TopicSettings) else TopicSettings.model_validate(settings or {})
        member_ids = sorted(set(members) | {p.id})
        for mid in member_ids:
            if self._participant(mid) is None:
                raise NotFound(f"no participant {mid!r}")
        now = self.clock()
        with self._tx():
            if self.db.execute("SELECT 1 FROM topics WHERE id = ?", (topic_id,)).fetchone():
                raise Conflict(f"topic {topic_id!r} already exists")
            self.db.execute(
                "INSERT INTO topics (id, title, goal, created_by, status, settings, created_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (topic_id, title.strip(), goal.strip(), p.id, TopicStatus.OPEN.value,
                 store.dumps(settings_.model_dump()), now, now + settings_.max_duration_s),
            )
            for mid in member_ids:
                self.db.execute(
                    "INSERT INTO topic_members (topic_id, participant_id, joined_at) VALUES (?, ?, ?)",
                    (topic_id, mid, now if mid == p.id else None),
                )
            self._emit(topic_id, "topic.opened", p.id, {
                "title": title.strip(), "goal": goal.strip(), "members": member_ids,
                "settings": settings_.model_dump(),
            })
        return self._topic_view(self._topic(p, topic_id))

    def add_member(self, p: Participant, topic_id: str, participant_id: str) -> dict[str, Any]:
        with self._tx():
            topic = self._writable_topic(p, topic_id)
            if p.id != topic["created_by"] and not p.is_approver:
                raise Forbidden("only the topic's creator or a human approver can add members")
            if self._participant(participant_id) is None:
                raise NotFound(f"no participant {participant_id!r}")
            self.db.execute(
                "INSERT OR IGNORE INTO topic_members (topic_id, participant_id) VALUES (?, ?)", (topic_id, participant_id)
            )
            self._emit(topic_id, "member.added", p.id, {"participant": participant_id, "title": topic["title"],
                                                       "goal": topic["goal"]})
        return self._topic_view(self._topic(p, topic_id))

    def remove_member(self, p: Participant, topic_id: str, participant_id: str) -> dict[str, Any]:
        with self._tx():
            topic = self._writable_topic(p, topic_id)
            if p.id != topic["created_by"] and not p.is_approver:
                raise Forbidden("only the topic's creator or a human approver can remove members")
            if participant_id == topic["created_by"]:
                raise HubError("the topic's creator cannot be removed")
            if participant_id not in self._members(topic_id):
                raise NotFound(f"{participant_id!r} is not a member of {topic_id!r}")
            self._detach(topic_id, participant_id, p.id)
        return self._topic_view(self._topic(p, topic_id))

    def _detach(self, topic_id: str, participant_id: str, actor: str) -> None:
        """Runs inside the caller's transaction."""
        now = self.clock()
        requeued = [r["id"] for r in self.db.execute(
            "SELECT id FROM tasks WHERE topic_id = ? AND claimed_by = ? AND status IN (?, ?)",
            (topic_id, participant_id, TaskStatus.IN_PROGRESS.value, TaskStatus.BLOCKED.value),
        ).fetchall()]
        for task_id in requeued:
            self.db.execute(
                "UPDATE tasks SET status = ?, claimed_by = NULL, lease_until = NULL, updated_at = ? WHERE id = ?",
                (TaskStatus.QUEUED.value, now, task_id),
            )
        self.db.execute(
            "UPDATE tasks SET assignee = NULL WHERE topic_id = ? AND assignee = ? AND status = ?",
            (topic_id, participant_id, TaskStatus.QUEUED.value),
        )
        self.db.execute(
            "UPDATE questions SET status = 'cancelled' WHERE topic_id = ? AND asked_to = ? AND status = 'open'",
            (topic_id, participant_id),
        )
        # A voter who leaves takes their vote along, and the votes left may now settle the proposal.
        for r in self.db.execute(
            "SELECT * FROM proposals WHERE topic_id = ? AND status = 'open'", (topic_id,)
        ).fetchall():
            voters = [v for v in store.loads(r["voters"]) if v != participant_id]
            votes = {k: v for k, v in store.loads(r["votes"]).items() if k != participant_id}
            status, outcome = _settle(ProposalPolicy(r["policy"]), voters, votes)
            self.db.execute(
                "UPDATE proposals SET voters = ?, votes = ?, status = ?, outcome = ?, decided_at = ? WHERE id = ?",
                (store.dumps(voters), store.dumps(votes), status, outcome, now if status != "open" else None, r["id"]),
            )
            if status != "open":
                self._emit(topic_id, "proposal.closed", SYSTEM_ACTOR, {
                    "proposal_id": r["id"], "question": r["text"], "status": status, "outcome": outcome,
                    "votes": votes,
                })
        self.db.execute(
            "DELETE FROM topic_members WHERE topic_id = ? AND participant_id = ?", (topic_id, participant_id)
        )
        self._emit(topic_id, "member.removed", actor, {"participant": participant_id, "requeued_tasks": requeued},
                   audience=[*self._members(topic_id), participant_id])

    def update_topic_settings(self, p: Participant, topic_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        if not p.is_approver:
            raise Forbidden("only a human approver can change topic settings")
        with self._tx():
            topic = self._topic(p, topic_id)
            if topic["status"] == TopicStatus.CLOSED:
                raise Conflict(f"topic {topic_id!r} is closed")
            unknown = sorted(set(changes) - set(TopicSettings.model_fields))
            if unknown:
                raise HubError(f"not topic settings: {unknown}")
            old = self._settings(topic)
            try:
                new = TopicSettings.model_validate(old.model_dump() | changes)
            except ValidationError as exc:
                raise HubError("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())) from exc
            if new == old:  # nothing to tell the members
                return self._topic_view(topic)
            # The duration counts from when the topic last opened: its creation, or its last reopening.
            expires_at = topic["expires_at"] - old.max_duration_s + new.max_duration_s
            status = topic["status"]
            if status == TopicStatus.STALE and expires_at > self.clock():
                status = TopicStatus.OPEN.value
            self.db.execute(
                "UPDATE topics SET settings = ?, expires_at = ?, status = ? WHERE id = ?",
                (store.dumps(new.model_dump()), expires_at, status, topic_id),
            )
            self._emit(topic_id, "topic.settings_changed", p.id, {"old": old.model_dump(), "new": new.model_dump()})
        return self._topic_view(self._topic(p, topic_id))

    def list_topics(self, p: Participant, include_closed: bool = False) -> list[dict[str, Any]]:
        if p.is_approver:
            rows = self.db.execute("SELECT * FROM topics ORDER BY created_at DESC").fetchall()
        else:
            rows = self.db.execute(
                "SELECT t.* FROM topics t JOIN topic_members m ON m.topic_id = t.id"
                " WHERE m.participant_id = ? ORDER BY t.created_at DESC",
                (p.id,),
            ).fetchall()
        return [self._topic_view(r) for r in rows if include_closed or r["status"] != TopicStatus.CLOSED]

    def close_topic(self, p: Participant, topic_id: str, summary: str, cancel_open_tasks: bool = False) -> dict[str, Any]:
        if not summary.strip():
            raise HubError("closing a topic needs a summary of what was done and what is left")
        with self._tx():
            topic = self._topic(p, topic_id)
            if topic["status"] == TopicStatus.CLOSED:
                raise Conflict(f"topic {topic_id!r} is already closed")
            owner = p.id == topic["created_by"] or p.is_approver
            if not owner and not (p.can_close and self._is_member(p, topic_id)):
                raise Forbidden("only the topic's creator, a human approver or a member allowed to close topics can close it")
            open_tasks = self.db.execute(
                f"SELECT id FROM tasks WHERE topic_id = ? AND status IN ({','.join('?' * len(OPEN_TASK_STATUSES))})",
                (topic_id, *[s.value for s in OPEN_TASK_STATUSES]),
            ).fetchall()
            if open_tasks and not (cancel_open_tasks and owner):
                ids = [r["id"] for r in open_tasks]
                raise Conflict(f"tasks {ids} are still open; review them first" + (
                    " or pass cancel_open_tasks=true" if owner else
                    "; only the topic's creator or a human approver can cancel them"))
            now = self.clock()
            for r in open_tasks:
                self.db.execute(
                    "UPDATE tasks SET status = ?, lease_until = NULL, updated_at = ? WHERE id = ?",
                    (TaskStatus.CANCELLED.value, now, r["id"]),
                )
            self.db.execute("UPDATE questions SET status = 'cancelled' WHERE topic_id = ? AND status = 'open'", (topic_id,))
            self.db.execute("UPDATE approvals SET status = 'cancelled' WHERE topic_id = ? AND status = 'pending'", (topic_id,))
            self.db.execute("UPDATE proposals SET status = 'cancelled' WHERE topic_id = ? AND status = 'open'", (topic_id,))
            self.db.execute(
                "UPDATE topics SET status = ?, closed_at = ?, close_summary = ? WHERE id = ?",
                (TopicStatus.CLOSED.value, now, summary.strip(), topic_id),
            )
            self._emit(topic_id, "topic.closed", p.id, {
                "summary": summary.strip(), "cancelled_tasks": [r["id"] for r in open_tasks],
            })
        return self._topic_view(self._topic(p, topic_id))

    def reopen_topic(self, p: Participant, topic_id: str, reason: str) -> dict[str, Any]:
        """A human approver opens a closed topic again. Its history stays, closing included; what closing
        cancelled stays cancelled, and its maximum duration counts again from now."""
        if not p.is_approver:
            raise Forbidden("only a human approver can reopen a topic")
        if not reason.strip():
            raise HubError("reopening a topic needs a reason")
        with self._tx():
            topic = self._topic(p, topic_id)
            if topic["status"] != TopicStatus.CLOSED:
                raise Conflict(f"topic {topic_id!r} is not closed")
            expires_at = self.clock() + self._settings(topic).max_duration_s
            self.db.execute(
                "UPDATE topics SET status = ?, closed_at = NULL, close_summary = NULL, expires_at = ? WHERE id = ?",
                (TopicStatus.OPEN.value, expires_at, topic_id),
            )
            self._emit(topic_id, "topic.reopened", p.id, {"reason": reason.strip()})
        return self._topic_view(self._topic(p, topic_id))

    def delete_topic(self, p: Participant, topic_id: str) -> dict[str, Any]:
        """A human approver deletes a closed topic for good, with everything in it. All that stays is a
        `topic.deleted` event of the hub itself, with the topic's id, who deleted it and when."""
        if not p.is_approver:
            raise Forbidden("only a human approver can delete a topic")
        # The lock spans the blobs' removal too, as in delete_file.
        with self._lock:
            with self._tx():
                topic = self._topic(p, topic_id)
                if topic["status"] != TopicStatus.CLOSED:
                    raise Conflict(f"topic {topic_id!r} is not closed; close it before deleting it")
                people = [r["id"] for r in self.db.execute(
                    "SELECT p.id FROM topic_members m JOIN participants p ON p.id = m.participant_id"
                    " WHERE m.topic_id = ? AND p.kind = ?", (topic_id, Kind.HUMAN.value)
                )]
                shared = self.db.execute("SELECT id, sha256 FROM files WHERE topic_id = ?", (topic_id,)).fetchall()
                for table in ("tasks", "questions", "approvals", "proposals", "events", "files", "topic_members"):
                    self.db.execute(f"DELETE FROM {table} WHERE topic_id = ?", (topic_id,))
                self.db.execute("DELETE FROM cursors WHERE scope = ?", (topic_id,))
                self.db.execute("DELETE FROM topics WHERE id = ?", (topic_id,))
                orphans = [sha for sha in {r["sha256"] for r in shared} if not self.db.execute(
                    "SELECT 1 FROM files WHERE sha256 = ? AND deleted_at IS NULL", (sha,)
                ).fetchone()]
                # Not an event of the topic, which would go with it. People's open tabs follow it; agents
                # were done with the topic when it closed, so it does not wake them.
                self._emit(None, "topic.deleted", p.id, {"topic_id": topic_id}, audience=[*people, *self._approvers()])
            file_ids = {r["id"] for r in shared}
            self._links = {k: v for k, v in self._links.items()
                           if v.get("topic_id") != topic_id and v.get("file_id") not in file_ids}
            for sha in orphans:
                self.files.remove(sha)
            # The write-ahead log may still hold the deleted text: fold it into the database and empty it.
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return {"topic_id": topic_id, "deleted": True}

    def post_note(self, p: Participant, topic_id: str, text: str, mentions: Iterable[str] = ()) -> dict[str, Any]:
        if not text.strip():
            raise HubError("empty note")
        mentions_ = sorted(set(mentions))
        with self._tx():
            topic = self._writable_topic(p, topic_id)
            members = set(self._members(topic_id))
            unknown = [m for m in mentions_ if m not in members]
            if unknown:
                raise HubError(f"not members of {topic_id!r}: {unknown}")
            self._count_message(p, topic)
            self._emit(topic_id, "note", p.id, {"text": text.strip(), "mentions": mentions_}, audience=mentions_)
        return {"ok": True}

    def _task_row(self, p: Participant, task_id: int) -> Any:
        row = self.db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise NotFound(f"no task {task_id}")
        self._topic(p, row["topic_id"])  # visibility
        return row

    @staticmethod
    def _steps(row: Any) -> list[dict[str, Any]]:
        """Steps never done in a cancelled task read as cancelled, not as work still pending."""
        steps = store.loads(row["steps"])
        if row["status"] == TaskStatus.CANCELLED:
            for s in steps:
                if s["status"] in (StepStatus.PENDING, StepStatus.IN_PROGRESS, StepStatus.BLOCKED):
                    s["status"] = "cancelled"
        return steps

    @classmethod
    def _task_view(cls, row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "topic": row["topic_id"],
            "title": row["title"],
            "instructions": row["instructions"],
            "status": row["status"],
            "created_by": row["created_by"],
            "assignee": row["assignee"],
            "role": row["role"],
            "claimed_by": row["claimed_by"],
            "lease_until": iso(row["lease_until"]),
            "summary": row["summary"],
            "review_note": row["review_note"],
            "requires_human_review": bool(row["requires_human_review"]),
            "steps": cls._steps(row),
            "created_at": iso(row["created_at"]),
            "updated_at": iso(row["updated_at"]),
        }

    def create_task(
        self,
        p: Participant,
        topic_id: str,
        title: str,
        steps: list[StepSpec] | list[dict[str, Any]],
        instructions: str = "",
        assignee: str | None = None,
        role: str | None = None,
        requires_human_review: bool = False,
    ) -> dict[str, Any]:
        if not title.strip():
            raise HubError("a task needs a title")
        specs = [s if isinstance(s, StepSpec) else StepSpec.model_validate(s) for s in steps]
        if not 1 <= len(specs) <= 50:
            raise HubError("a task needs between 1 and 50 steps")
        if assignee and role:
            raise HubError("give an assignee or a role, not both")
        with self._tx():
            topic = self._writable_topic(p, topic_id)
            members = self._members(topic_id)
            if assignee and assignee not in members:
                raise HubError(f"{assignee!r} is not a member of {topic_id!r}")
            self._count_message(p, topic)
            step_rows = [
                {"id": i, "description": s.description, "verify": s.verify, "needs_approval": s.needs_approval,
                 "approved": False, "status": StepStatus.PENDING.value, "evidence": "", "effects": []}
                for i, s in enumerate(specs, start=1)
            ]
            now = self.clock()
            human_review = requires_human_review or self._settings(topic).require_human_review
            cur = self.db.execute(
                "INSERT INTO tasks (topic_id, created_by, assignee, role, title, instructions, steps, status,"
                " requires_human_review, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (topic_id, p.id, assignee, role, title.strip(), instructions.strip(), store.dumps(step_rows),
                 TaskStatus.QUEUED.value, int(human_review), now, now),
            )
            task_id = cur.lastrowid
            if assignee:
                audience = [assignee]
            elif role:
                audience = [m for m in members if (mp := self._participant(m)) and role in mp.roles] or []
            else:
                audience = []
            self._emit(topic_id, "task.created", p.id, {
                "task_id": task_id, "title": title.strip(), "assignee": assignee, "role": role, "steps": len(specs),
            }, audience=audience)
        return self._task_view(self._task_row(p, task_id))

    def get_task(self, p: Participant, task_id: int) -> dict[str, Any]:
        return self._task_view(self._task_row(p, task_id))

    @staticmethod
    def _eligible(p: Participant, row: Any) -> bool:
        if row["assignee"] and row["assignee"] != p.id:
            return False
        if row["role"] and row["role"] not in p.roles:
            return False
        return True

    def claim_task(self, p: Participant, task_id: int | None = None, topic_id: str | None = None) -> dict[str, Any]:
        with self._tx():
            if task_id is not None:
                row = self._task_row(p, task_id)
                if row["status"] != TaskStatus.QUEUED:
                    raise Conflict(f"task {task_id} is {row['status']}" +
                                   (f", claimed by {row['claimed_by']}" if row["claimed_by"] else ""))
                if not self._eligible(p, row):
                    raise Forbidden(f"task {task_id} is for {row['assignee'] or 'role ' + str(row['role'])}")
            else:
                sql = ("SELECT t.* FROM tasks t JOIN topic_members m ON m.topic_id = t.topic_id"
                       " JOIN topics tp ON tp.id = t.topic_id"
                       " WHERE m.participant_id = ? AND t.status = ? AND tp.status = ?")
                args: list[Any] = [p.id, TaskStatus.QUEUED.value, TopicStatus.OPEN.value]
                if topic_id:
                    sql += " AND t.topic_id = ?"
                    args.append(topic_id)
                candidates = [r for r in self.db.execute(sql + " ORDER BY t.id", args).fetchall() if self._eligible(p, r)]
                if not candidates:
                    return {"task": None, "message": "no queued task for you"}
                row = candidates[0]
            topic = self._writable_topic(p, row["topic_id"])
            if topic["status"] != TopicStatus.OPEN:
                raise Conflict(f"topic {topic['id']!r} is {topic['status']}")
            now = self.clock()
            self.db.execute(
                "UPDATE tasks SET status = ?, claimed_by = ?, lease_until = ?, updated_at = ? WHERE id = ?",
                (TaskStatus.IN_PROGRESS.value, p.id, now + self._settings(topic).lease_s, now, row["id"]),
            )
            self._emit(row["topic_id"], "task.claimed", p.id, {"task_id": row["id"], "title": row["title"]},
                       audience=[row["created_by"]])
            claimed_id = row["id"]
        return {"task": self._task_view(self._task_row(p, claimed_id))}

    def report_progress(
        self,
        p: Participant,
        task_id: int,
        updates: list[StepUpdate] | list[dict[str, Any]],
        note: str = "",
        summary: str = "",
    ) -> dict[str, Any]:
        updates_ = [u if isinstance(u, StepUpdate) else StepUpdate.model_validate(u) for u in updates]
        if not updates_:
            raise HubError("report at least one step")
        summary = summary.strip()
        if len(summary) > SUMMARY_MAX:
            raise HubError(f"keep the summary under {SUMMARY_MAX} characters; the evidence goes in the steps")
        with self._tx():
            row = self._task_row(p, task_id)
            if row["claimed_by"] != p.id:
                raise Forbidden(f"task {task_id} is not claimed by you; claim it first")
            if row["status"] not in (TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED):
                raise Conflict(f"task {task_id} is {row['status']}")
            topic = self._topic(p, row["topic_id"])
            if topic["status"] == TopicStatus.CLOSED:
                raise Conflict(f"topic {topic['id']!r} is closed")
            steps = store.loads(row["steps"])
            by_id = {s["id"]: s for s in steps}
            seen: set[int] = set()
            now = self.clock()
            for u in updates_:
                if u.id not in by_id:
                    raise HubError(
                        f"task {task_id} has no step {u.id} (steps are {sorted(by_id)}). Only report the task's own "
                        "steps; if more work is needed, ask the task's creator."
                    )
                if u.id in seen:
                    raise HubError(f"step {u.id} reported twice")
                seen.add(u.id)
                step = by_id[u.id]
                if step["needs_approval"] and not step["approved"] and u.status in (StepStatus.IN_PROGRESS, StepStatus.DONE):
                    raise Forbidden(f"step {u.id} needs a human approval before it runs; call request_approval")
                if u.status == StepStatus.SKIPPED and not self._approval_denied(task_id, step):
                    raise Forbidden(
                        f"step {u.id} cannot be skipped: only a step whose approval a human denied can be. "
                        "If you think it is not needed, say so to the task's creator."
                    )
                if u.status in (StepStatus.DONE, StepStatus.BLOCKED, StepStatus.FAILED) and not u.evidence.strip():
                    raise HubError(f"step {u.id}: a {u.status.value} step needs evidence")
                if u.status == StepStatus.SKIPPED and not u.evidence.strip():
                    raise HubError(f"step {u.id}: a skipped step needs the reason in `evidence`")
            for u in updates_:
                step = by_id[u.id]
                step["status"] = u.status.value
                if u.evidence.strip():
                    step["evidence"] = u.evidence.strip()
                for effect in u.effects:
                    record = effect.model_dump() | {"at": iso(now), "by": p.id}
                    step["effects"].append(record)
                    self._emit(row["topic_id"], "effect.recorded", p.id,
                               {"task_id": task_id, "step_id": u.id} | record, audience=[row["created_by"]])
            statuses = [s["status"] for s in steps]
            if all(s in STEP_CLOSED for s in statuses):
                status = TaskStatus.REVIEW
            elif any(s == StepStatus.BLOCKED for s in statuses):
                status = TaskStatus.BLOCKED
            else:
                status = TaskStatus.IN_PROGRESS
            if status == TaskStatus.REVIEW and not summary:
                summary = _clip(note.strip(), SUMMARY_MAX)  # clients that predate `summary` put it in the note
            if status == TaskStatus.REVIEW and not summary and not row["summary"]:
                raise HubError(
                    "this report finishes the task: add a `summary`, a few lines for the reviewer with what you did "
                    "and what you found. The full evidence stays in the steps, for whoever asks with get_task."
                )
            self.db.execute(
                "UPDATE tasks SET steps = ?, status = ?, summary = COALESCE(?, summary), lease_until = ?,"
                " updated_at = ? WHERE id = ?",
                (store.dumps(steps), status.value, summary or None,
                 None if status == TaskStatus.REVIEW else now + self._settings(topic).lease_s, now, task_id),
            )
            event = "task.review_requested" if status == TaskStatus.REVIEW else "task.progress"
            self._emit(row["topic_id"], event, p.id, {
                "task_id": task_id, "title": row["title"], "status": status.value, "summary": summary,
                "note": _clip(note.strip(), SUMMARY_MAX),
                "steps": [{"id": u.id, "status": u.status.value, "evidence": _clip(u.evidence.strip())}
                          for u in updates_],
            }, audience=[row["created_by"]])
        return self.get_task(p, task_id)

    def review_task(self, p: Participant, task_id: int, accept: bool, note: str = "") -> dict[str, Any]:
        with self._tx():
            row = self._task_row(p, task_id)
            if p.id != row["created_by"] and not p.is_approver:
                raise Forbidden("only the task's creator or a human approver can review it")
            if row["status"] != TaskStatus.REVIEW:
                raise Conflict(f"task {task_id} is {row['status']}, not waiting for review")
            if accept and row["requires_human_review"] and not p.is_approver:
                raise Forbidden(
                    f"task {task_id} requires a human approver to accept it. You can send it back with a note, "
                    "or post your own check as a note for the human."
                )
            if not accept and not note.strip():
                raise HubError("say what is wrong when rejecting")
            now = self.clock()
            if accept:
                self.db.execute(
                    "UPDATE tasks SET status = ?, review_note = ?, updated_at = ? WHERE id = ?",
                    (TaskStatus.DONE.value, note.strip() or None, now, task_id),
                )
            else:
                topic = self._topic(p, row["topic_id"])
                self.db.execute(
                    "UPDATE tasks SET status = ?, review_note = ?, lease_until = ?, updated_at = ? WHERE id = ?",
                    (TaskStatus.IN_PROGRESS.value, note.strip(), now + self._settings(topic).lease_s, now, task_id),
                )
            self._emit(row["topic_id"], "task.reviewed", p.id,
                       {"task_id": task_id, "title": row["title"], "accepted": accept, "note": note.strip()},
                       audience=[row["claimed_by"]] if row["claimed_by"] else [])
        return self.get_task(p, task_id)

    def cancel_task(self, p: Participant, task_id: int, reason: str) -> dict[str, Any]:
        if not reason.strip():
            raise HubError("say why the task is cancelled")
        with self._tx():
            row = self._task_row(p, task_id)
            if p.id != row["created_by"] and not p.is_approver:
                raise Forbidden("only the task's creator or a human approver can cancel it")
            if row["status"] not in OPEN_TASK_STATUSES:
                raise Conflict(f"task {task_id} is {row['status']}")
            self.db.execute(
                "UPDATE tasks SET status = ?, lease_until = NULL, review_note = ?, updated_at = ? WHERE id = ?",
                (TaskStatus.CANCELLED.value, reason.strip(), self.clock(), task_id),
            )
            self._emit(row["topic_id"], "task.cancelled", p.id, {"task_id": task_id, "reason": reason.strip()},
                       audience=[row["claimed_by"]] if row["claimed_by"] else [])
        return self.get_task(p, task_id)

    def ask_question(
        self,
        p: Participant,
        topic_id: str,
        to: str,
        question: str,
        options: list[str],
        task_id: int | None = None,
    ) -> dict[str, Any]:
        options_ = _check_options(options)
        if not question.strip():
            raise HubError("empty question")
        with self._tx():
            topic = self._writable_topic(p, topic_id)
            if to == p.id or to not in self._members(topic_id):
                raise HubError(f"{to!r} is not another member of {topic_id!r}")
            if task_id is not None and self._task_row(p, task_id)["topic_id"] != topic_id:
                raise HubError(f"task {task_id} is not in topic {topic_id!r}")
            pending = self.db.execute(
                "SELECT id FROM questions WHERE topic_id = ? AND asked_by = ? AND status = 'open'", (topic_id, p.id)
            ).fetchone()
            if pending:
                raise Conflict(f"you already have an open question (#{pending['id']}) here; wait for its answer or withdraw it with cancel_question")
            self._count_message(p, topic)
            cur = self.db.execute(
                "INSERT INTO questions (topic_id, task_id, asked_by, asked_to, text, options, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
                (topic_id, task_id, p.id, to, question.strip(), store.dumps(options_), self.clock()),
            )
            qid = cur.lastrowid
            self._emit(topic_id, "question.asked", p.id, {
                "question_id": qid, "to": to, "question": question.strip(), "options": options_, "task_id": task_id,
            }, audience=[to])
        return {"question_id": qid, "status": "open"}

    def answer_question(self, p: Participant, question_id: int, option: str) -> dict[str, Any]:
        with self._tx():
            row = self.db.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
            if row is None:
                raise NotFound(f"no question {question_id}")
            self._topic(p, row["topic_id"])
            if row["asked_to"] != p.id:
                raise Forbidden(f"question {question_id} was asked to {row['asked_to']}")
            if row["status"] != "open":
                raise Conflict(f"question {question_id} is {row['status']}")
            answer = _pick_option(store.loads(row["options"]), option)
            self.db.execute(
                "UPDATE questions SET status = 'answered', answer = ?, answered_at = ? WHERE id = ?",
                (answer, self.clock(), question_id),
            )
            self._emit(row["topic_id"], "question.answered", p.id,
                       {"question_id": question_id, "question": row["text"], "answer": answer},
                       audience=[row["asked_by"]])
        return {"question_id": question_id, "answer": answer}

    def cancel_question(self, p: Participant, question_id: int, reason: str = "") -> dict[str, Any]:
        """Withdraw an open question. Its asker can, so can the member it was asked to (to turn it down)
        and any human approver. Both ends of the question are told, so nobody keeps waiting on it."""
        with self._tx():
            row = self.db.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
            if row is None:
                raise NotFound(f"no question {question_id}")
            self._topic(p, row["topic_id"])
            if p.id not in (row["asked_by"], row["asked_to"]) and not p.is_approver:
                raise Forbidden("only who asked the question, who it was asked to, or a human approver can cancel it")
            if row["status"] != "open":
                raise Conflict(f"question {question_id} is {row['status']}")
            self.db.execute(
                "UPDATE questions SET status = 'cancelled', answered_at = ? WHERE id = ?", (self.clock(), question_id)
            )
            self._emit(row["topic_id"], "question.cancelled", p.id,
                       {"question_id": question_id, "question": row["text"], "asked_by": row["asked_by"],
                        "to": row["asked_to"], "reason": reason.strip()},
                       audience=[who for who in (row["asked_by"], row["asked_to"]) if who != p.id])
        return {"question_id": question_id, "status": "cancelled"}

    # Files shared in a topic. They are only for passing files around (a spec, a log, a report, a
    # picture); talking happens in notes, questions and tasks.

    @staticmethod
    def _file_view(r: Any) -> dict[str, Any]:
        return {"id": r["id"], "topic": r["topic_id"], "name": r["name"], "size": r["size"], "mime": r["mime"],
                "text": bool(r["is_text"]), "sha256": r["sha256"], "uploaded_by": r["uploaded_by"],
                "uploaded_at": iso(r["created_at"])}

    def _topic_files(self, topic_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM files WHERE topic_id = ? AND deleted_at IS NULL ORDER BY id", (topic_id,)
        ).fetchall()
        return [self._file_view(r) for r in rows]

    def _file_row(self, p: Participant, file_id: int) -> Any:
        row = self.db.execute("SELECT * FROM files WHERE id = ? AND deleted_at IS NULL", (file_id,)).fetchone()
        if row is None:
            raise NotFound(f"no file {file_id}")
        self._topic(p, row["topic_id"])
        return row

    def _files_used(self) -> int:
        return self.db.execute("SELECT COALESCE(SUM(size), 0) AS used FROM files WHERE deleted_at IS NULL").fetchone()["used"]

    def check_upload(self, p: Participant, topic_id: str, size: int | None = None) -> None:
        """Fails early, before any byte is stored, when the upload cannot be accepted."""
        self._writable_topic(p, topic_id)
        if size is not None:
            if size > self.max_file_bytes:
                raise TooLarge(f"files are limited to {self.max_file_bytes // files.MB} MB")
            if self._files_used() + size > self.files_quota_bytes:
                raise Conflict(f"the hub's space for files ({self.files_quota_bytes // files.MB} MB) is full")

    def begin_upload(self, limit: int | None = None) -> files.Upload:
        return self.files.begin(min(limit, self.max_file_bytes) if limit else self.max_file_bytes)

    # One-time links let an agent move a file with its shell (curl), so the bytes never pass through
    # its model: the link is asked for over MCP, and its secret is the only credential it carries.
    def upload_link(self, p: Participant, topic_id: str, name: str, size: int | None = None) -> dict[str, Any]:
        self.check_upload(p, topic_id, size)
        clean = files.clean_name(name)
        return self._new_link(p, {"kind": "upload", "topic_id": topic_id, "name": clean, "limit": size}) | {
            "name": clean, "max_bytes": min(size, self.max_file_bytes) if size else self.max_file_bytes}

    def download_link(self, p: Participant, file_id: int) -> dict[str, Any]:
        view = self._file_view(self._file_row(p, file_id))
        return self._new_link(p, {"kind": "download", "file_id": file_id}) | {"file": view}

    def _new_link(self, p: Participant, spec: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        secret = "csl_" + secrets.token_urlsafe(32)
        with self._lock:
            self._links = {k: v for k, v in self._links.items() if v["expires_at"] > now}
            self._links[hash_token(secret)] = spec | {"participant_id": p.id, "expires_at": now + LINK_TTL_S}
        return {"secret": secret, "expires_at": iso(now + LINK_TTL_S)}

    def take_link(self, secret: str, kind: str) -> tuple[Participant, dict[str, Any]]:
        """Spends a link: it works once, before it expires, and only for what it was made for. Whoever
        asked for it is checked again, so a removed agent or member cannot use one it still holds."""
        with self._lock:
            key = hash_token(secret or "")
            link = self._links.get(key)
            if link is None or link["kind"] != kind or link["expires_at"] <= self.clock():
                raise NotFound("this link is unknown, already used or expired; ask for a new one")
            del self._links[key]
        p = self._participant(link["participant_id"])
        if p is None:
            raise NotFound("this link is unknown, already used or expired; ask for a new one")
        return p, link

    def add_file(self, p: Participant, topic_id: str, name: str, upload: files.Upload) -> dict[str, Any]:
        """Keeps a finished upload in the topic and tells its members."""
        sha = upload.finish()
        try:
            with self._tx():
                topic = self._writable_topic(p, topic_id)
                if self._files_used() + upload.size > self.files_quota_bytes:
                    raise Conflict(f"the hub's space for files ({self.files_quota_bytes // files.MB} MB) is full")
                self._count_message(p, topic)
                clean = files.clean_name(name)
                mime = files.guess_type(clean, upload.head)
                cur = self.db.execute(
                    "INSERT INTO files (topic_id, name, size, sha256, mime, is_text, uploaded_by, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (topic_id, clean, upload.size, sha, mime, int(files.looks_like_text(upload.head)), p.id, self.clock()),
                )
                self.files.keep(upload, sha)
                file_id = cur.lastrowid
                self._emit(topic_id, "file.added", p.id,
                           {"file_id": file_id, "name": clean, "size": upload.size, "mime": mime})
        except BaseException:
            upload.abort()
            raise
        return self._file_view(self.db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone())

    def add_file_bytes(self, p: Participant, topic_id: str, name: str, data: bytes) -> dict[str, Any]:
        self.check_upload(p, topic_id, len(data))
        upload = self.begin_upload()
        try:
            upload.write(data)
        except files.TooLarge as exc:
            raise TooLarge(str(exc)) from exc
        return self.add_file(p, topic_id, name, upload)

    def list_files(self, p: Participant, topic_id: str) -> list[dict[str, Any]]:
        self._topic(p, topic_id)
        return self._topic_files(topic_id)

    def file_info(self, p: Participant, file_id: int) -> tuple[dict[str, Any], Path]:
        row = self._file_row(p, file_id)
        return self._file_view(row), self.files.path(row["sha256"])

    def read_file(
        self, p: Participant, file_id: int, offset: int | None = None, limit: int | None = None, raw: bool = False
    ) -> dict[str, Any]:
        """A piece of a file for an agent: lines of text, a whole picture, or base64 bytes.

        Text is read by lines (`offset` is the first line, from 1) and pictures whole; anything else,
        or anything with `raw`, by bytes (`offset` from 0), base64-encoded."""
        info, path = self.file_info(p, file_id)
        if not raw and info["mime"] in files.IMAGE_TYPES and info["size"] <= READ_IMAGE_MAX:
            return info | {"kind": "image", "data": path.read_bytes()}
        if not raw and info["text"]:
            lines = path.read_text("utf-8", errors="replace").splitlines(keepends=True)
            start = max(1, offset or 1)
            count = max(1, min(limit or READ_LINES, READ_LINES_MAX))
            chunk: list[str] = []
            size = 0
            for line in lines[start - 1 : start - 1 + count]:
                if chunk and size + len(line) > READ_CHARS_MAX:
                    break
                chunk.append(line[:READ_CHARS_MAX])
                size += len(chunk[-1])
            end = start - 1 + len(chunk)
            return info | {"kind": "text", "total_lines": len(lines), "offset": start,
                           "next_offset": end + 1 if end < len(lines) else None, "text": "".join(chunk)}
        start = max(0, offset or 0)
        count = max(1, min(limit or READ_BYTES, READ_BYTES_MAX))
        with path.open("rb") as fh:
            fh.seek(start)
            data = fh.read(count)
        end = start + len(data)
        return info | {"kind": "bytes", "offset": start, "next_offset": end if end < info["size"] else None,
                       "base64": base64.b64encode(data).decode()}

    def delete_file(self, p: Participant, file_id: int) -> dict[str, Any]:
        """Its uploader or a human approver deletes it; in a closed topic, only an approver."""
        # The lock spans the blob's removal too, so an upload of the same content cannot slip in between.
        with self._lock:
            with self._tx():
                row = self._file_row(p, file_id)
                topic = self._topic(p, row["topic_id"])
                if p.id != row["uploaded_by"] and not p.is_approver:
                    raise Forbidden("only who uploaded the file or a human approver can delete it")
                if topic["status"] == TopicStatus.CLOSED and not p.is_approver:
                    raise Conflict(f"topic {row['topic_id']!r} is closed; its files stay as they are")
                self.db.execute(
                    "UPDATE files SET deleted_at = ?, deleted_by = ? WHERE id = ?", (self.clock(), p.id, file_id)
                )
                orphan = not self.db.execute(
                    "SELECT 1 FROM files WHERE sha256 = ? AND deleted_at IS NULL", (row["sha256"],)
                ).fetchone()
                self._emit(row["topic_id"], "file.deleted", p.id, {"file_id": file_id, "name": row["name"]})
            # The same content may be shared under another name or topic; it goes once nobody holds it.
            if orphan:
                self.files.remove(row["sha256"])
        return {"file_id": file_id, "deleted": True}

    def _approval_denied(self, task_id: int, step: dict[str, Any]) -> bool:
        """Whether the last decision on this step's approval was a denial: the one case a step may be skipped."""
        if not step["needs_approval"] or step["approved"]:
            return False
        last = self.db.execute(
            "SELECT status FROM approvals WHERE task_id = ? AND step_id = ? ORDER BY id DESC LIMIT 1",
            (task_id, step["id"]),
        ).fetchone()
        return last is not None and last["status"] == "denied"

    def request_approval(self, p: Participant, task_id: int, step_id: int, reason: str) -> dict[str, Any]:
        if not reason.strip():
            raise HubError("say what will be done and why it needs approval")
        with self._tx():
            row = self._task_row(p, task_id)
            if p.id not in (row["claimed_by"], row["created_by"]):
                raise Forbidden("only the task's worker or creator can request its approvals")
            self._writable_topic(p, row["topic_id"])
            step = next((s for s in store.loads(row["steps"]) if s["id"] == step_id), None)
            if step is None:
                raise HubError(f"task {task_id} has no step {step_id}")
            if not step["needs_approval"]:
                raise HubError(f"step {step_id} does not need approval")
            if step["approved"]:
                raise Conflict(f"step {step_id} is already approved")
            if self.db.execute(
                "SELECT 1 FROM approvals WHERE task_id = ? AND step_id = ? AND status = 'pending'", (task_id, step_id)
            ).fetchone():
                raise Conflict(f"an approval for step {step_id} is already pending")
            approvers = self._approvers()
            if not approvers:
                raise HubError("no human approver is registered in this hub")
            cur = self.db.execute(
                "INSERT INTO approvals (topic_id, task_id, step_id, requested_by, reason, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, 'pending', ?)",
                (row["topic_id"], task_id, step_id, p.id, reason.strip(), self.clock()),
            )
            aid = cur.lastrowid
            self._emit(row["topic_id"], "approval.requested", p.id, {
                "approval_id": aid, "task_id": task_id, "step_id": step_id,
                "step": step["description"], "reason": reason.strip(),
            }, audience=approvers)
        return {"approval_id": aid, "status": "pending"}

    def decide_approval(self, p: Participant, approval_id: int, approve: bool, note: str = "") -> dict[str, Any]:
        if not p.is_approver:
            raise Forbidden("only a human approver can decide approvals")
        with self._tx():
            row = self.db.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            if row is None:
                raise NotFound(f"no approval {approval_id}")
            if row["status"] != "pending":
                raise Conflict(f"approval {approval_id} is {row['status']}")
            status = "granted" if approve else "denied"
            self.db.execute(
                "UPDATE approvals SET status = ?, decided_by = ?, note = ?, decided_at = ? WHERE id = ?",
                (status, p.id, note.strip(), self.clock(), approval_id),
            )
            task = self.db.execute("SELECT * FROM tasks WHERE id = ?", (row["task_id"],)).fetchone()
            if approve:
                steps = store.loads(task["steps"])
                for s in steps:
                    if s["id"] == row["step_id"]:
                        s["approved"] = True
                self.db.execute("UPDATE tasks SET steps = ? WHERE id = ?", (store.dumps(steps), task["id"]))
            payload = {"approval_id": approval_id, "task_id": row["task_id"], "step_id": row["step_id"],
                       "status": status, "note": note.strip()}
            if not approve:
                payload["next"] = (f"Do not run step {row['step_id']}. If the task can do without it, report it as "
                                   "`skipped` with the reason, so the rest goes to review; otherwise ask the task's "
                                   "creator how to go on.")
            self._emit(row["topic_id"], "approval.decided", p.id, payload,
                       audience=[row["requested_by"], task["created_by"]])
        return {"approval_id": approval_id, "status": status}

    def propose(
        self,
        p: Participant,
        topic_id: str,
        question: str,
        options: list[str],
        policy: str = ProposalPolicy.MAJORITY.value,
        voters: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        options_ = _check_options(options)
        policy_ = ProposalPolicy(policy)
        if not question.strip():
            raise HubError("empty proposal")
        with self._tx():
            topic = self._writable_topic(p, topic_id)
            members = self._members(topic_id)
            voters_ = sorted(set(voters)) if voters else members
            unknown = [v for v in voters_ if v not in members]
            if unknown:
                raise HubError(f"not members of {topic_id!r}: {unknown}")
            if policy_ == ProposalPolicy.HUMAN and not self._approvers():
                raise HubError("policy 'human' needs a human approver in this hub")
            self._count_message(p, topic)
            cur = self.db.execute(
                "INSERT INTO proposals (topic_id, created_by, text, options, policy, voters, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
                (topic_id, p.id, question.strip(), store.dumps(options_), policy_.value, store.dumps(voters_),
                 self.clock()),
            )
            pid = cur.lastrowid
            audience = set(voters_) | (set(self._approvers()) if policy_ == ProposalPolicy.HUMAN else set())
            self._emit(topic_id, "proposal.opened", p.id, {
                "proposal_id": pid, "question": question.strip(), "options": options_, "policy": policy_.value,
                "voters": voters_,
            }, audience=audience)
        return {"proposal_id": pid, "status": "open"}

    def vote(self, p: Participant, proposal_id: int, option: str, comment: str = "") -> dict[str, Any]:
        with self._tx():
            row = self.db.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
            if row is None:
                raise NotFound(f"no proposal {proposal_id}")
            self._topic(p, row["topic_id"])
            if row["status"] != "open":
                raise Conflict(f"proposal {proposal_id} is {row['status']}")
            policy = ProposalPolicy(row["policy"])
            voters = store.loads(row["voters"])
            if p.id not in voters and not (policy == ProposalPolicy.HUMAN and p.is_approver):
                raise Forbidden(f"you are not a voter on proposal {proposal_id}")
            votes: dict[str, str] = store.loads(row["votes"])
            if p.id in votes:
                raise Conflict(f"you already voted {votes[p.id]!r} on proposal {proposal_id}")
            choice = _pick_option(store.loads(row["options"]), option)
            votes[p.id] = choice
            if policy == ProposalPolicy.HUMAN:
                status, outcome = ("decided", choice) if p.is_approver else ("open", None)
            else:
                status, outcome = _settle(policy, voters, votes)
            self.db.execute(
                "UPDATE proposals SET votes = ?, status = ?, outcome = ?, decided_at = ? WHERE id = ?",
                (store.dumps(votes), status, outcome, self.clock() if status != "open" else None, proposal_id),
            )
            self._emit(row["topic_id"], "proposal.voted", p.id,
                       {"proposal_id": proposal_id, "option": choice, "comment": comment.strip()},
                       audience=[row["created_by"]])
            if status != "open":
                self._emit(row["topic_id"], "proposal.closed", SYSTEM_ACTOR, {
                    "proposal_id": proposal_id, "question": row["text"], "status": status, "outcome": outcome,
                    "votes": votes,
                })
        return {"proposal_id": proposal_id, "status": status, "outcome": outcome, "votes": votes}

    def fetch_events(self, p: Participant, topic_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Each topic (and '*' for all) keeps its own cursor, so two sessions of one participant on
        different topics never steal each other's events."""
        scope = topic_id or "*"
        with self._tx():
            if topic_id:
                self._topic(p, topic_id)
                self._join(p, topic_id)
            row = self.db.execute(
                "SELECT last_seq FROM cursors WHERE participant_id = ? AND scope = ?", (p.id, scope)
            ).fetchone()
            out, cursor = self._scan(p, row["last_seq"] if row else 0, topic_id, limit, skip_own=True)
            self.db.execute(
                "INSERT INTO cursors (participant_id, scope, last_seq) VALUES (?, ?, ?)"
                " ON CONFLICT (participant_id, scope) DO UPDATE SET last_seq = excluded.last_seq",
                (p.id, scope, cursor),
            )
            for tid in {e["topic_id"] for e in out if e["topic_id"]}:
                self._join(p, tid)
        return [self._public_event(e) for e in out]

    def events_after(
        self, p: Participant, after: int, topic_id: str | None = None, limit: int = 100
    ) -> tuple[list[dict[str, Any]], int]:
        """Moves no cursor, for UIs open in several tabs. Includes p's own events."""
        with self._tx():
            if topic_id:
                self._topic(p, topic_id)
            out, last = self._scan(p, after, topic_id, limit, skip_own=False)
            for tid in {e["topic_id"] for e in out if e["topic_id"]}:
                self._join(p, tid)
        return [self._public_event(e) for e in out], last

    def head_seq(self) -> int:
        row = self.db.execute("SELECT MAX(seq) AS seq FROM events").fetchone()
        return row["seq"] or 0

    def topic_history(
        self, p: Participant, topic_id: str, before: int | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        self._topic(p, topic_id)
        limit = max(1, min(limit, 500))
        out: list[dict[str, Any]] = []
        upper = before if before is not None else self.head_seq() + 1
        while len(out) < limit:
            rows = self.db.execute(
                "SELECT * FROM events WHERE topic_id = ? AND seq < ? ORDER BY seq DESC LIMIT 500", (topic_id, upper)
            ).fetchall()
            if not rows:
                break
            for r in rows:
                upper = r["seq"]
                if self._visible(p, r, None, skip_own=False):
                    out.append(self._event_row(r))
                    if len(out) >= limit:
                        break
        return [self._public_event(e) for e in reversed(out)]

    @staticmethod
    def _event_row(r: Any) -> dict[str, Any]:
        return {"seq": r["seq"], "topic_id": r["topic_id"], "type": r["type"], "actor": r["actor"],
                "audience": store.loads(r["audience"]), "data": store.loads(r["data"]), "created_at": r["created_at"]}

    @staticmethod
    def _visible(p: Participant, r: Any, my_topics: set[str] | None, skip_own: bool) -> bool:
        if skip_own and r["actor"] == p.id:
            return False
        # An event of the hub itself belongs to no topic: only its audience decides.
        if my_topics is not None and r["topic_id"] is not None and r["topic_id"] not in my_topics:
            return False
        audience = store.loads(r["audience"])
        return not audience or p.id in audience or p.is_approver or r["actor"] == p.id

    def _scan(
        self, p: Participant, after: int, topic_id: str | None, limit: int, skip_own: bool
    ) -> tuple[list[dict[str, Any]], int]:
        limit = max(1, min(limit, 200))
        my_topics = None if p.is_approver else {
            r["topic_id"] for r in self.db.execute(
                "SELECT topic_id FROM topic_members WHERE participant_id = ?", (p.id,)
            ).fetchall()
        }
        out: list[dict[str, Any]] = []
        cursor = after
        while len(out) < limit:
            sql = "SELECT * FROM events WHERE seq > ?"
            args: list[Any] = [cursor]
            if topic_id:
                sql += " AND topic_id = ?"
                args.append(topic_id)
            rows = self.db.execute(sql + " ORDER BY seq LIMIT 200", args).fetchall()
            if not rows:
                break
            for r in rows:
                cursor = r["seq"]
                if self._visible(p, r, my_topics, skip_own):
                    out.append(self._event_row(r))
                    if len(out) >= limit:
                        break
        return out, cursor

    def _join(self, p: Participant, topic_id: str) -> None:
        row = self.db.execute(
            "SELECT joined_at FROM topic_members WHERE topic_id = ? AND participant_id = ?", (topic_id, p.id)
        ).fetchone()
        if row is None or row["joined_at"] is not None:
            return
        self.db.execute(
            "UPDATE topic_members SET joined_at = ? WHERE topic_id = ? AND participant_id = ?",
            (self.clock(), topic_id, p.id),
        )
        self._emit(topic_id, "member.joined", p.id, {"participant": p.id})

    async def wait(
        self, p: Participant, topic_id: str | None = None, timeout_s: float = 30, limit: int = 50
    ) -> list[dict[str, Any]]:
        events, _ = await self._block(p, timeout_s, lambda: (self.fetch_events(p, topic_id, limit), 0))
        return events

    async def wait_after(
        self, p: Participant, after: int, topic_id: str | None = None, timeout_s: float = 30, limit: int = 100
    ) -> tuple[list[dict[str, Any]], int]:
        state = {"after": after}

        def fetch() -> tuple[list[dict[str, Any]], int]:
            events, last = self.events_after(p, state["after"], topic_id, limit)
            state["after"] = last
            return events, last

        return await self._block(p, timeout_s, fetch)

    async def _block(
        self, p: Participant, timeout_s: float, fetch: Callable[[], tuple[list[dict[str, Any]], int]]
    ) -> tuple[list[dict[str, Any]], int]:
        timeout_s = max(0.0, min(float(timeout_s), MAX_WAIT_S))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        self._waiting[p.id] += 1
        try:
            while True:
                signal = asyncio.Event()
                self._waiters[signal] = loop
                try:
                    self.sweep()
                    events, last = fetch()
                    remaining = deadline - loop.time()
                    if events or remaining <= 0:
                        return events, last
                    try:
                        await asyncio.wait_for(signal.wait(), min(remaining, SWEEP_EVERY_S))
                    except TimeoutError:
                        pass
                finally:
                    self._waiters.pop(signal, None)
        finally:
            self._waiting[p.id] -= 1
            self._waited[p.id] = self.clock()

    def sweep(self) -> None:
        now = self.clock()
        with self._tx():
            expired = self.db.execute(
                "SELECT * FROM tasks WHERE status IN (?, ?) AND lease_until IS NOT NULL AND lease_until < ?",
                (TaskStatus.IN_PROGRESS.value, TaskStatus.BLOCKED.value, now),
            ).fetchall()
            for t in expired:
                self.db.execute(
                    "UPDATE tasks SET status = ?, claimed_by = NULL, lease_until = NULL, updated_at = ? WHERE id = ?",
                    (TaskStatus.QUEUED.value, now, t["id"]),
                )
                self._emit(t["topic_id"], "task.lease_expired", SYSTEM_ACTOR,
                           {"task_id": t["id"], "title": t["title"], "was_claimed_by": t["claimed_by"]},
                           audience=[t["created_by"], t["claimed_by"]])
            stale = self.db.execute(
                "SELECT id FROM topics WHERE status = ? AND expires_at < ?", (TopicStatus.OPEN.value, now)
            ).fetchall()
            for t in stale:
                self.db.execute("UPDATE topics SET status = ? WHERE id = ?", (TopicStatus.STALE.value, t["id"]))
                self._emit(t["id"], "topic.expired", SYSTEM_ACTOR, {"reason": "max_duration_s passed"})
            silent = self.db.execute(
                "SELECT m.topic_id, m.participant_id, p.last_seen_at, t.settings FROM topic_members m"
                " JOIN participants p ON p.id = m.participant_id JOIN topics t ON t.id = m.topic_id"
                " WHERE t.status = ? AND p.kind = ? AND m.joined_at IS NOT NULL AND m.silent_notified = 0",
                (TopicStatus.OPEN.value, Kind.AGENT.value),
            ).fetchall()
            for s in silent:
                timeout = store.loads(s["settings"])["heartbeat_timeout_s"]
                if s["last_seen_at"] is not None and now - s["last_seen_at"] > timeout:
                    self.db.execute(
                        "UPDATE topic_members SET silent_notified = 1 WHERE topic_id = ? AND participant_id = ?",
                        (s["topic_id"], s["participant_id"]),
                    )
                    self._emit(s["topic_id"], "member.silent", SYSTEM_ACTOR,
                               {"participant": s["participant_id"], "last_seen": iso(s["last_seen_at"])})

    def topic_status(self, p: Participant, topic_id: str) -> dict[str, Any]:
        topic = self._topic(p, topic_id)
        settings = self._settings(topic)
        now = self.clock()
        members = []
        for r in self.db.execute(
            "SELECT m.*, p.kind, p.display_name, p.client, p.last_seen_at FROM topic_members m"
            " JOIN participants p ON p.id = m.participant_id WHERE m.topic_id = ? ORDER BY m.participant_id",
            (topic_id,),
        ).fetchall():
            silent = (r["kind"] == Kind.AGENT and r["last_seen_at"] is not None
                      and now - r["last_seen_at"] > settings.heartbeat_timeout_s)
            members.append({"id": r["participant_id"], "kind": r["kind"], "display_name": r["display_name"],
                            "client": r["client"], "joined": r["joined_at"] is not None, "silent": silent,
                            "messages_sent": r["messages_sent"]}
                           | self._presence(r["participant_id"], r["last_seen_at"]))
        waiting_on: list[dict[str, Any]] = []
        tasks = []
        for r in self.db.execute("SELECT * FROM tasks WHERE topic_id = ? ORDER BY id", (topic_id,)).fetchall():
            tasks.append({"id": r["id"], "title": r["title"], "status": r["status"], "assignee": r["assignee"],
                          "role": r["role"], "claimed_by": r["claimed_by"], "created_by": r["created_by"],
                          "requires_human_review": bool(r["requires_human_review"]), "summary": r["summary"],
                          "steps": [{"id": s["id"], "status": s["status"], "evidence": _clip(s["evidence"])}
                                    for s in self._steps(r)]})
            if r["status"] == TaskStatus.QUEUED:
                who = r["assignee"] or (f"role:{r['role']}" if r["role"] else "any member")
                waiting_on.append({"who": who, "what": f"claim task {r['id']}"})
            elif r["status"] in (TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED):
                waiting_on.append({"who": r["claimed_by"], "what": f"finish task {r['id']} ({r['status']})"})
            elif r["status"] == TaskStatus.REVIEW:
                who = "a human approver" if r["requires_human_review"] else r["created_by"]
                waiting_on.append({"who": who, "what": f"review task {r['id']}"})
        questions = [
            {"id": r["id"], "from": r["asked_by"], "to": r["asked_to"], "question": r["text"],
             "options": store.loads(r["options"]), "task_id": r["task_id"]}
            for r in self.db.execute(
                "SELECT * FROM questions WHERE topic_id = ? AND status = 'open' ORDER BY id", (topic_id,)
            ).fetchall()
        ]
        waiting_on += [{"who": q["to"], "what": f"answer question {q['id']}"} for q in questions]
        approvals = [
            {"id": r["id"], "task_id": r["task_id"], "step_id": r["step_id"], "requested_by": r["requested_by"],
             "reason": r["reason"]}
            for r in self.db.execute(
                "SELECT * FROM approvals WHERE topic_id = ? AND status = 'pending' ORDER BY id", (topic_id,)
            ).fetchall()
        ]
        waiting_on += [{"who": "a human approver", "what": f"decide approval {a['id']}"} for a in approvals]
        proposals = []
        for r in self.db.execute(
            "SELECT * FROM proposals WHERE topic_id = ? AND status = 'open' ORDER BY id", (topic_id,)
        ).fetchall():
            votes = store.loads(r["votes"])
            missing = [v for v in store.loads(r["voters"]) if v not in votes]
            proposals.append({"id": r["id"], "question": r["text"], "options": store.loads(r["options"]),
                              "policy": r["policy"], "votes": votes, "missing_votes": missing})
            waiting_on += [{"who": v, "what": f"vote on proposal {r['id']}"} for v in missing]
        effects = [
            {"seq": r["seq"], "by": r["actor"]} | store.loads(r["data"])
            for r in self.db.execute(
                "SELECT * FROM events WHERE topic_id = ? AND type = 'effect.recorded' ORDER BY seq DESC LIMIT 10",
                (topic_id,),
            ).fetchall()
        ]
        return {
            "topic": self._topic_view(topic),
            "members": members,
            "tasks": tasks,
            "open_questions": questions,
            "pending_approvals": approvals,
            "open_proposals": proposals,
            "waiting_on": waiting_on,
            "recent_effects": effects,
            "files": self._topic_files(topic_id),
        }

    def my_work(self, p: Participant) -> dict[str, Any]:
        topics = self.list_topics(p)
        open_ids = [t["id"] for t in topics]
        result: dict[str, Any] = {"me": p.public(), "topics": [{"id": t["id"], "title": t["title"],
                                                               "status": t["status"]} for t in topics]}
        if not open_ids:
            return result | {"claimable_tasks": [], "my_tasks": [], "to_review": [], "questions_for_me": [],
                             "votes_for_me": [], "approvals_to_decide": []}
        marks = ",".join("?" * len(open_ids))
        tasks = self.db.execute(f"SELECT * FROM tasks WHERE topic_id IN ({marks}) ORDER BY id", open_ids).fetchall()
        result["claimable_tasks"] = [{"id": t["id"], "topic": t["topic_id"], "title": t["title"]} for t in tasks
                                     if t["status"] == TaskStatus.QUEUED and self._eligible(p, t)]
        result["my_tasks"] = [{"id": t["id"], "topic": t["topic_id"], "title": t["title"], "status": t["status"]}
                              for t in tasks if t["claimed_by"] == p.id
                              and t["status"] in (TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED)]
        # Tasks that need a human review go to the approvers, not to their creator.
        result["to_review"] = [
            {"id": t["id"], "topic": t["topic_id"], "title": t["title"], "created_by": t["created_by"],
             "summary": t["summary"], "requires_human_review": bool(t["requires_human_review"])}
            for t in tasks
            if t["status"] == TaskStatus.REVIEW and (
                (p.is_approver and t["requires_human_review"])
                or (t["created_by"] == p.id and (p.is_approver or not t["requires_human_review"]))
            )
        ]
        result["questions_for_me"] = [
            {"id": q["id"], "topic": q["topic_id"], "from": q["asked_by"], "question": q["text"],
             "options": store.loads(q["options"])}
            for q in self.db.execute(
                f"SELECT * FROM questions WHERE topic_id IN ({marks}) AND asked_to = ? AND status = 'open'",
                [*open_ids, p.id],
            ).fetchall()
        ]
        result["votes_for_me"] = [
            {"id": r["id"], "topic": r["topic_id"], "question": r["text"], "options": store.loads(r["options"])}
            for r in self.db.execute(
                f"SELECT * FROM proposals WHERE topic_id IN ({marks}) AND status = 'open'", open_ids
            ).fetchall()
            if p.id not in store.loads(r["votes"])
            and (p.id in store.loads(r["voters"]) or (r["policy"] == ProposalPolicy.HUMAN and p.is_approver))
        ]
        result["approvals_to_decide"] = [
            {"id": r["id"], "topic": r["topic_id"], "task_id": r["task_id"], "step_id": r["step_id"],
             "reason": r["reason"], "requested_by": r["requested_by"]}
            for r in self.db.execute(
                f"SELECT * FROM approvals WHERE topic_id IN ({marks}) AND status = 'pending'", open_ids
            ).fetchall()
        ] if p.is_approver else []
        return result
