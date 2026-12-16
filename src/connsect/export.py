"""A topic as a document to keep: Markdown or PDF, built from what the reader is allowed to see."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import __version__
from .hub import Hub, Participant

FONTS = Path(__file__).parent / "fonts"
# Same palette and hash as frontend/src/identity.ts, so people keep their colors and sigils on paper.
HUES = ["#3557d4", "#0e8a7e", "#c2307f", "#c4412b", "#9a6412", "#7a45c4", "#2f7d4a", "#1f78c8", "#8e3a6a", "#4b55a8"]
INK, INK_2, INK_3 = "#141a22", "#4f5966", "#85909c"
PAPER, PAPER_SUNK, RULE = "#f3f5f7", "#e7ebef", "#d5dbe1"
TONES = {"success": ("#1d7a4f", "#dcf1e5"), "warn": ("#95580a", "#fbeccf"), "danger": ("#b42318", "#fbe1dd"),
         "info": ("#2c5bc7", "#e2e9fa"), "neutral": (INK_2, PAPER_SUNK)}
# A note continues the previous one, without a new header, when the same person writes again this soon.
CONTINUE_S = 5 * 60
KNOWN_CLIENTS = [(r"claude[- ]?code", "Claude Code"), (r"codex", "Codex"), (r"opencode", "opencode"),
                 (r"gemini", "Gemini CLI"), (r"cursor", "Cursor"), (r"hermes", "Hermes")]


@dataclass
class Person:
    id: str
    name: str
    kind: str
    icon: dict[str, Any] | None = None
    client: str | None = None


@dataclass
class Entry:
    at: datetime
    actor: str
    note: bool
    text: str
    detail: str = ""
    to: list[str] = field(default_factory=list)
    tone: str = "neutral"


@dataclass
class Transcript:
    topic: dict[str, Any]
    people: dict[str, Person]
    entries: list[Entry]
    tz: tzinfo
    tz_name: str
    exported_by: str
    exported_at: datetime

    def person(self, pid: str) -> Person:
        return self.people.get(pid) or Person(pid, "The hub" if pid == "hub" else pid, "hub" if pid == "hub" else "agent")

    def name(self, pid: str) -> str:
        return self.person(pid).name

    def local(self, at: datetime) -> datetime:
        return at.astimezone(self.tz)


def zone(name: str | None) -> tuple[tzinfo, str]:
    try:
        return (ZoneInfo(name), name) if name else (timezone.utc, "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc, "UTC"


def parse_iso(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def build(hub: Hub, p: Participant, topic_id: str, tz: str | None = None) -> Transcript:
    """Everything the reader can see in the topic, oldest first. Raises like topic_status if they cannot."""
    status = hub.topic_status(p, topic_id)
    people = {
        d["id"]: Person(d["id"], d["display_name"], d["kind"], d.get("icon"), d.get("client"))
        for d in hub.directory(p)
    }
    events: list[dict[str, Any]] = []
    before = None
    while True:
        page = hub.topic_history(p, topic_id, before, 500)
        events[:0] = page
        if len(page) < 500:
            break
        before = page[0]["seq"]
    zone_, zone_name = zone(tz)
    t = Transcript(status["topic"], people, [], zone_, zone_name, p.display_name, datetime.now(timezone.utc))
    for e in events:
        when = parse_iso(e["at"]) or t.exported_at
        if e["type"] == "note":
            to = [t.name(m) for m in e["data"].get("mentions") or []]
            t.entries.append(Entry(when, e["actor"], True, e["data"].get("text", ""), to=to))
        else:
            text, detail, tone = describe(e, t.name)
            t.entries.append(Entry(when, e["actor"], False, text, detail, tone=tone))
    return t


def describe(e: dict[str, Any], name: Any) -> tuple[str, str, str]:
    """One sentence per event, as the topic window shows it (frontend/src/format.ts)."""
    d, kind = e["data"], e["type"]
    label = lambda s: str(s).replace("_", " ")  # noqa: E731
    task = f"#{d.get('task_id')}"
    match kind:
        case "topic.opened":
            return "opened the topic", "", "info"
        case "topic.closed":
            return "closed the topic", d.get("summary") or "", "success"
        case "topic.reopened":
            return "reopened the topic", d.get("reason") or "", "warn"
        case "topic.expired":
            return "The topic reached its maximum duration and is now stale.", "", "warn"
        case "topic.settings_changed":
            old, new = d.get("old") or {}, d.get("new") or {}
            diff = "\n".join(f"{k}: {old.get(k)} → {v}" for k, v in new.items() if old.get(k) != v)
            return "changed the topic settings", diff, "info"
        case "member.added":
            return f"added {name(d.get('participant'))}", "", "neutral"
        case "member.removed":
            back = ", ".join(f"#{n}" for n in d.get("requeued_tasks") or [])
            return f"removed {name(d.get('participant'))}", f"tasks back in the queue: {back}" if back else "", "neutral"
        case "member.joined":
            return "joined", "", "neutral"
        case "member.silent":
            return f"{name(d.get('participant'))} has gone silent", "", "warn"
        case "task.created":
            who = name(d["assignee"]) if d.get("assignee") else f"role {d['role']}" if d.get("role") else "anyone"
            return f"created task {task} · {d.get('title', '')}", f"for {who}", "info"
        case "task.claimed":
            return f"claimed task {task} · {d.get('title', '')}", "", "info"
        case "task.review_requested":
            return f"finished task {task}, waiting for review", d.get("summary") or "", "warn"
        case "task.progress":
            steps = [f"step {s['id']}: {label(s['status'])}" + (f" — {s['evidence']}" if s.get("evidence") else "")
                     for s in d.get("steps") or []]
            return f"reported on task {task} · now {label(d.get('status', ''))}", "\n".join(
                steps + ([d["note"]] if d.get("note") else [])), "info"
        case "task.reviewed":
            accepted = bool(d.get("accepted"))
            return (f"accepted task {task}" if accepted else f"sent task {task} back"), d.get("note") or "", (
                "success" if accepted else "warn")
        case "task.cancelled":
            return f"cancelled task {task}", d.get("reason") or "", "neutral"
        case "task.lease_expired":
            return (f"Task {task} went back to the queue: {name(d.get('was_claimed_by'))} stopped responding.",
                    "", "warn")
        case "effect.recorded":
            return (f"{d.get('action')} · {d.get('target')}",
                    f"{d.get('before') or '?'} → {d.get('after') or '?'}\nundo: {d.get('undo')}", "info")
        case "question.asked":
            options = "\n".join(f"{i}. {o}" for i, o in enumerate(d.get("options") or [], 1))
            return f"asked {name(d.get('to'))}: {d.get('question')}", options, "warn"
        case "question.answered":
            return f"answered “{d.get('question')}”: {d.get('answer')}", "", "success"
        case "question.cancelled":
            verb = ("withdrew the question" if e["actor"] == d.get("asked_by")
                    else "turned down" if e["actor"] == d.get("to") else "cancelled the question")
            return f"{verb} “{d.get('question')}”", d.get("reason") or "", "neutral"
        case "file.added":
            return f"shared the file {d.get('name')} ({file_size(d.get('size') or 0)})", "", "info"
        case "file.deleted":
            return f"deleted the file {d.get('name')}", "", "neutral"
        case "approval.requested":
            return f"requests approval for step {d.get('step_id')} of task {task}", d.get("reason") or "", "warn"
        case "approval.decided":
            granted = d.get("status") == "granted"
            return (f"{d.get('status')} approval for step {d.get('step_id')} of task {task}", d.get("note") or "",
                    "success" if granted else "danger")
        case "proposal.opened":
            return f"proposes: {d.get('question')}", f"{' · '.join(d.get('options') or [])}  ({d.get('policy')})", "info"
        case "proposal.voted":
            return f"voted “{d.get('option')}”", d.get("comment") or "", "neutral"
        case "proposal.closed":
            if d.get("status") == "decided":
                return f"Decided: {d.get('outcome')}", d.get("question") or "", "success"
            return f"No consensus on “{d.get('question')}”", "", "warn"
    return kind, "", "neutral"


def file_size(size: int) -> str:
    """As the topic window writes it (fileSize in frontend/src/format.ts)."""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{round(size / 1024)} KB"
    return f"{size / (1024 * 1024):.{1 if size < 10 * 1024 * 1024 else 0}f} MB"


def client_label(client: str | None) -> str:
    if not client:
        return ""
    for pattern, label in KNOWN_CLIENTS:
        if re.search(pattern, client, re.I):
            return label
    return client.split(" ")[0]


def day(at: datetime) -> str:
    return f"{at:%A}, {at.day} {at:%B %Y}"


def stamp(at: datetime) -> str:
    return f"{at.day} {at:%b %Y}, {at:%H:%M}"


def continues(entries: list[Entry], i: int) -> bool:
    prev, cur = (entries[i - 1] if i else None), entries[i]
    return bool(prev and prev.note and cur.note and prev.actor == cur.actor
                and (cur.at - prev.at).total_seconds() < CONTINUE_S)


def _header_facts(t: Transcript) -> list[tuple[str, str]]:
    topic = t.topic
    opened = parse_iso(topic["created_at"])
    closed = parse_iso(topic.get("closed_at"))
    facts = [("Topic", topic["id"]), ("Status", topic["status"])]
    if opened:
        facts.append(("Opened", f"{stamp(t.local(opened))} by {t.name(topic['created_by'])}"))
    if closed:
        facts.append(("Closed", stamp(t.local(closed))))
    return facts


def _member_line(t: Transcript, pid: str) -> str:
    person = t.person(pid)
    kind = "person" if person.kind == "human" else "agent"
    return " · ".join(x for x in (kind, client_label(person.client)) if x)


def _footer(t: Transcript) -> str:
    return (f"Exported from Connsect {__version__} by {t.exported_by} on {stamp(t.local(t.exported_at))}. "
            f"Times in {t.tz_name}.")


# Markdown ----------------------------------------------------------------------------------------


def markdown(t: Transcript) -> str:
    topic = t.topic
    out = [f"# {topic['title']}", ""]
    for label, value in _header_facts(t):
        out.append(f"- **{label}:** " + (f"`{value}`" if label == "Topic" else value))
    members = ", ".join(f"{t.name(m)} ({_member_line(t, m)})" for m in topic["members"])
    out += [f"- **Members:** {members}", ""]
    if topic.get("goal"):
        out += ["## Goal", "", topic["goal"].strip(), ""]
    if topic.get("close_summary"):
        out += ["## Summary", "", topic["close_summary"].strip(), ""]
    out += ["## Conversation", ""]
    last_day = None
    in_list = False
    for i, e in enumerate(t.entries):
        local = t.local(e.at)
        new_day = local.date() != last_day
        if new_day:
            last_day = local.date()
            out += ([""] if in_list else []) + [f"### {day(local)}", ""]
            in_list = False
        if e.note:
            if in_list:
                out.append("")
                in_list = False
            if new_day or not continues(t.entries, i):
                to = f" · to {', '.join(e.to)}" if e.to else ""
                out += [f"**{t.name(e.actor)}** · {local:%H:%M}{to}", ""]
            out += [e.text.strip(), ""]
            continue
        who = "" if e.actor == "hub" else f"**{t.name(e.actor)}** "
        out.append(f"- *{local:%H:%M}* · {who}{e.text}")
        out += [f"  > {line}" if line else "  >" for line in e.detail.strip().splitlines()]
        in_list = True
    if in_list:
        out.append("")
    out += ["---", "", f"*{_footer(t)}*", ""]
    return "\n".join(out)


# PDF ---------------------------------------------------------------------------------------------

_fonts_ready = False


def _register_fonts() -> set[int]:
    """Recursive in four static cuts: Linear for the UI and agents, Casual for people, Mono for evidence."""
    global _fonts_ready
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if not _fonts_ready:
        for name, file in (("Rec", "RecursiveSansLnrSt-Regular.ttf"), ("Rec-Bold", "RecursiveSansLnrSt-SemiBold.ttf"),
                           ("Rec-Casual", "RecursiveSansCslSt-Regular.ttf"), ("Rec-Mono", "RecursiveMonoLnrSt-Regular.ttf")):
            pdfmetrics.registerFont(TTFont(name, str(FONTS / file)))
        pdfmetrics.registerFontFamily("Rec", normal="Rec", bold="Rec-Bold", italic="Rec", boldItalic="Rec-Bold")
        pdfmetrics.registerFontFamily("Rec-Casual", normal="Rec-Casual", bold="Rec-Bold", italic="Rec-Casual",
                                      boldItalic="Rec-Bold")
        _fonts_ready = True
    return set(pdfmetrics.getFont("Rec").face.charToGlyph)


def fnv(text: str) -> int:
    """FNV-1a over UTF-16 code units, like JavaScript's charCodeAt."""
    h = 0x811C9DC5
    raw = text.encode("utf-16-le")
    for i in range(0, len(raw), 2):
        h ^= raw[i] | raw[i + 1] << 8
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def sigil(seed: str) -> list[bool]:
    bits = fnv(f"{seed}:sigil")
    for salt in range(8):
        if 6 <= bin(bits & 0x7FFF).count("1") <= 11:
            break
        bits = fnv(f"{seed}:sigil:{salt}")
    cells: list[bool] = []
    for row in range(5):
        half = [(bits >> (row * 3 + col)) & 1 == 1 for col in range(3)]
        cells += [half[0], half[1], half[2], half[1], half[0]]
    return cells


def color_of(person: Person) -> str:
    chosen = (person.icon or {}).get("color")
    return HUES[chosen] if isinstance(chosen, int) and 0 <= chosen < len(HUES) else HUES[fnv(person.id) % len(HUES)]


def initials(name: str) -> str:
    words = [w for w in re.split(r"[\s._-]+", re.sub(r"[()[\]]", " ", name).strip()) if w]
    if not words:
        return "?"
    return words[0][0].upper() if len(words) == 1 else (words[0][0] + words[1][0]).upper()


def draw_avatar(c: Any, x: float, y: float, size: float, person: Person, fill: str | None = None) -> None:
    """The topic window's avatar at (x, y), its lower-left corner: sigil for agents, initials for people."""
    from reportlab.lib.colors import HexColor

    c.saveState()
    unit = size / 40
    if person.kind == "hub":
        c.setFillColor(HexColor(PAPER_SUNK))
        c.setStrokeColor(HexColor(RULE))
        c.roundRect(x, y, size, size, 11 * unit, stroke=1, fill=1)
        c.setStrokeColor(HexColor(INK_3))
        c.setLineWidth(3 * unit)
        path = c.beginPath()
        for i, (px, py) in enumerate(((20, 11), (29, 20), (20, 29), (11, 20), (20, 11))):
            (path.lineTo if i else path.moveTo)(x + px * unit, y + size - py * unit)
        c.drawPath(path, stroke=1, fill=0)
    elif person.kind == "human":
        c.setFillColor(HexColor(fill or color_of(person)))
        c.circle(x + size / 2, y + size / 2, size / 2, stroke=0, fill=1)
        c.setFillColor(HexColor("#ffffff"))
        c.setFont("Rec-Bold", size * 0.4)
        c.drawCentredString(x + size / 2, y + size / 2 - size * 0.14, initials(person.name))
    else:
        c.setFillColor(HexColor(fill or color_of(person)))
        c.roundRect(x, y, size, size, 11 * unit, stroke=0, fill=1)
        c.setFillColor(HexColor("#ffffff"))
        c.setFillAlpha(0.94)
        cell = 24 / 5 * unit
        for i, on in enumerate(sigil((person.icon or {}).get("seed") or person.id)):
            if on:
                cx, cy = 8 * unit + (i % 5) * cell, 8 * unit + (i // 5) * cell
                c.rect(x + cx, y + size - cy - cell - 0.3 * unit, cell + 0.3 * unit, cell + 0.3 * unit, stroke=0, fill=1)
    c.restoreState()


# Markdown on paper --------------------------------------------------------------------------------

# A bare address in a note becomes a link, as in the topic window. A closing mark that ends a sentence
# stays out of it.
BARE_URL = re.compile(r"https?://[^\s<]+[^\s<.,;:!?)\]'\"]")
MENTION = re.compile(r"(?<![\w.@-])@([a-z0-9][a-z0-9-]*)")


def _markdown_parser() -> Any:
    """The rules the topic window renders notes with (markdown-it, raw HTML off), so paper agrees."""
    from markdown_it import MarkdownIt

    return MarkdownIt("commonmark", {"html": False, "breaks": True}).enable(["table", "strikethrough"])


class MarkdownFlow:
    """A note's Markdown as reportlab flowables: paragraphs, headings, lists, quotes, code and tables.

    Links keep their address after the text, in grey, so the page shows where each one goes. Images
    become links, as in the topic window. `clean` drops what the fonts cannot draw."""

    def __init__(self, clean: Any, members: list[str]):
        self.md = _markdown_parser()
        self.clean = clean
        self.members = set(members)

    def render(self, text: str, base: Any, width: float) -> list[Any]:
        return self._blocks(self.md.parse(text or ""), base, width)

    # Inline ---------------------------------------------------------------------------------------

    def _text(self, raw: str) -> str:
        """Plain text with its bare addresses as links and the members' @ids marked, as on screen."""
        info = TONES["info"][0]

        def mentions(part: str) -> str:
            return MENTION.sub(
                lambda m: f'<font color="{info}"><b>{m.group(0)}</b></font>' if m.group(1) in self.members else m.group(0),
                escape(part),
            )

        text = self.clean(raw)
        out: list[str] = []
        at = 0
        for m in BARE_URL.finditer(text):
            url = escape(m.group(0))
            out += [mentions(text[at:m.start()]), f'<a href="{escape(m.group(0), {chr(34): "&quot;"})}" color="{info}">{url}</a>']
            at = m.end()
        out.append(mentions(text[at:]))
        return "".join(out)

    def inline(self, children: list[Any] | None, base: Any) -> str:
        info = TONES["info"][0]
        # Recursive has no italic cut: emphasis takes the other voice, casual for agents, linear for people.
        em_font = "Rec" if base.fontName == "Rec-Casual" else "Rec-Casual"
        code = f'<font face="Rec-Mono" size="{base.fontSize * 0.88:.1f}" backColor="{PAPER_SUNK}">'
        out: list[str] = []
        links: list[tuple[str, list[str]]] = []

        def address(href: str, label: str) -> str:
            shown = href.removeprefix("mailto:")
            if not href or label.strip() in (href, shown):
                return ""
            return f' <font color="{INK_3}">({escape(self.clean(shown))})</font>'

        for tok in children or []:
            kind = tok.type
            if links and kind in ("text", "code_inline"):
                links[-1][1].append(tok.content)
            if kind == "text":
                out.append(self._text(tok.content) if not links else escape(self.clean(tok.content)))
            elif kind in ("softbreak", "hardbreak"):
                out.append("<br/>")
            elif kind in ("strong_open", "strong_close"):
                out.append("<b>" if kind.endswith("open") else "</b>")
            elif kind in ("em_open", "em_close"):
                out.append(f'<font name="{em_font}">' if kind.endswith("open") else "</font>")
            elif kind in ("s_open", "s_close"):
                out.append("<strike>" if kind.endswith("open") else "</strike>")
            elif kind == "code_inline":
                out.append(f"{code}{escape(self.clean(tok.content))}</font>")
            elif kind == "link_open":
                href = str(tok.attrGet("href") or "")
                links.append((href, []))
                out.append(f'<a href="{escape(href, {chr(34): "&quot;"})}" color="{info}">')
            elif kind == "link_close" and links:
                href, label = links.pop()
                out.append("</a>" + address(href, "".join(label)))
            elif kind == "image":
                src = str(tok.attrGet("src") or "")
                alt = tok.content or src
                out.append(f'<a href="{escape(src, {chr(34): "&quot;"})}" color="{info}">{escape(self.clean(alt))}</a>'
                           + address(src, alt))
        return "".join(out)

    # Blocks ---------------------------------------------------------------------------------------

    def _blocks(self, tokens: list[Any], base: Any, width: float) -> list[Any]:
        from reportlab.lib.colors import HexColor
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.platypus import HRFlowable, Paragraph, Preformatted

        from .box import Box

        flow: list[Any] = []
        lists: list[dict[str, Any]] = []
        bullet: str | None = None
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            kind = tok.type
            indent = 13 * len(lists)
            if kind in ("bullet_list_open", "ordered_list_open"):
                lists.append({"ordered": kind == "ordered_list_open", "n": int(tok.attrGet("start") or 1)})
            elif kind in ("bullet_list_close", "ordered_list_close"):
                lists.pop()
            elif kind == "list_item_open" and lists:
                item = lists[-1]
                bullet = f"{item['n']}." if item["ordered"] else "•"
                item["n"] += 1
            elif kind == "paragraph_open":
                style = ParagraphStyle(f"p{indent}", parent=base, leftIndent=indent, bulletIndent=max(0, indent - 11),
                                       bulletFontName=base.fontName, spaceBefore=0, spaceAfter=3.5)
                flow.append(Paragraph(self.inline(tokens[i + 1].children, base), style, bulletText=bullet))
                bullet = None
                i += 2
            elif kind == "heading_open":
                size = base.fontSize + {1: 3, 2: 1.5}.get(int(tok.tag[1]), 0.5)
                style = ParagraphStyle(f"h{tok.tag}", parent=base, fontName="Rec-Bold", fontSize=size,
                                       leading=size * 1.35, leftIndent=indent, spaceBefore=4, spaceAfter=2.5)
                flow.append(Paragraph(self.inline(tokens[i + 1].children, base), style))
                i += 2
            elif kind in ("fence", "code_block"):
                size = 7.5
                inner = width - indent - 14
                style = ParagraphStyle("code", parent=base, fontName="Rec-Mono", fontSize=size, leading=size * 1.4,
                                       textColor=HexColor(INK_2))
                pre = Preformatted(self.clean(tok.content.rstrip("\n")), style, maxLineLength=max(20, int(inner / (size * 0.6))),
                                   newLineChars="")
                flow.append(Box([pre], indent=indent, pad=(7, 5, 7, 6), fill=PAPER, space_after=4))
            elif kind == "hr":
                flow.append(HRFlowable(width="100%", thickness=0.6, color=HexColor(RULE), spaceBefore=3, spaceAfter=5))
            elif kind == "blockquote_open":
                end = self._close(tokens, i)
                quoted = ParagraphStyle("quote", parent=base, textColor=HexColor(INK_2))
                inner = self._blocks(tokens[i + 1:end], quoted, width - indent - 10)
                flow.append(Box(inner, indent=indent, pad=(10, 0, 0, 0), bar=RULE, space_after=4))
                i = end
            elif kind == "table_open":
                end = self._close(tokens, i)
                flow.append(Box([self._table(tokens[i + 1:end], base, width - indent)], indent=indent, space_after=4))
                i = end
            i += 1
        return flow

    @staticmethod
    def _close(tokens: list[Any], i: int) -> int:
        """The index of the token that closes the one opened at i."""
        depth = 0
        for j in range(i, len(tokens)):
            depth += tokens[j].nesting
            if depth == 0:
                return j
        return len(tokens) - 1

    def _table(self, tokens: list[Any], base: Any, width: float) -> Any:
        from reportlab.lib.colors import HexColor
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.platypus import Paragraph, Table, TableStyle

        cell = ParagraphStyle("cell", parent=base, fontSize=base.fontSize - 1, leading=(base.fontSize - 1) * 1.35,
                              leftIndent=0, spaceAfter=0)
        head = ParagraphStyle("head-cell", parent=cell, fontName="Rec-Bold")
        rows: list[list[Any]] = []
        header = 0
        for j, tok in enumerate(tokens):
            if tok.type == "tr_open":
                rows.append([])
            elif tok.type in ("th_open", "td_open") and rows:
                if tok.type == "th_open" and len(rows) == 1:
                    header = 1
                text = self.inline(tokens[j + 1].children if j + 1 < len(tokens) else [], base)
                rows[-1].append(Paragraph(text, head if tok.type == "th_open" else cell))
        cols = max((len(r) for r in rows), default=1)
        rows = [r + [""] * (cols - len(r)) for r in rows]
        # A page ends between rows, so a row that could outgrow one becomes several, with no line between them.
        side = min(6, width / cols / 4)  # tens of columns leave little room for the space around their text
        pieces = [self._short_rows(r, width / cols - 2 * side) for r in rows]
        top = len(pieces[0]) if pieces else 0
        table = Table([r for p in pieces for r in p], colWidths=[width / cols] * cols,
                      repeatRows=header if top == 1 else 0, hAlign="LEFT")
        line = (0.5, HexColor(RULE))
        style = [("BOX", (0, 0), (-1, -1), *line), ("LINEBEFORE", (1, 0), (-1, -1), *line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                 ("LEFTPADDING", (0, 0), (-1, -1), side), ("RIGHTPADDING", (0, 0), (-1, -1), side)]
        at = 0
        for p in pieces:
            end = at + len(p) - 1
            style += [("LINEABOVE", (0, at), (-1, at), *line), ("LINEBELOW", (0, end), (-1, end), *line)]
            if len(p) > 1:
                style += [("BOTTOMPADDING", (0, at), (-1, end - 1), 0), ("TOPPADDING", (0, at + 1), (-1, end), 0)]
            at = end + 1
        if header:
            style.append(("BACKGROUND", (0, 0), (-1, top - 1), HexColor(PAPER_SUNK)))
        table.setStyle(TableStyle(style))
        return table

    @staticmethod
    def _short_rows(row: list[Any], width: float, limit: float = 200) -> list[list[Any]]:
        """The row's cells cut into rows of at most `limit` points of text."""
        out: list[list[Any]] = []
        while True:
            now: list[Any] = []
            rest: list[Any] = []
            for cell in row:
                parts = cell.split(width, limit) if cell and cell.wrap(width, limit)[1] > limit else []
                now.append(parts[0] if len(parts) > 1 else cell)
                rest.append(parts[1] if len(parts) > 1 else "")
            out.append(now)
            if not any(rest):
                return out
            row = rest


def pdf(t: Transcript) -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import Flowable, Indenter, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from .box import Box

    glyphs = _register_fonts()

    def clean(text: str) -> str:
        # Recursive has no emoji; dropping what the font cannot draw beats printing empty boxes.
        return "".join(ch for ch in text if ch in "\n\t" or ord(ch) in glyphs)

    def inline(text: str) -> str:
        """Titles and hub event lines: **bold**, `code` and line breaks. Notes go through MarkdownFlow."""
        html = escape(clean(text.strip()))
        html = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html)
        html = re.sub(r"`([^`\n]+)`", r'<font face="Rec-Mono" size="8.5">\1</font>', html)
        return html.replace("\n", "<br/>")

    def style(name: str, **kw: Any) -> ParagraphStyle:
        base = {"fontName": "Rec", "fontSize": 9.5, "leading": 13.5, "textColor": HexColor(INK)}
        return ParagraphStyle(name, **(base | kw))

    s_kicker = style("kicker", fontName="Rec-Bold", fontSize=7.5, leading=10, textColor=HexColor(INK_3))
    s_title = style("title", fontName="Rec-Bold", fontSize=21, leading=25, spaceBefore=6, spaceAfter=4)
    s_fact = style("fact", fontSize=8.5, leading=12, textColor=HexColor(INK_2))
    s_label = style("label", fontName="Rec-Bold", fontSize=7.5, leading=12, textColor=HexColor(INK_3))
    s_h2 = style("h2", fontName="Rec-Bold", fontSize=11, leading=15, spaceBefore=12, spaceAfter=6)
    s_head = style("head", fontSize=9, leading=12, textColor=HexColor(INK_3))
    s_agent = style("agent")
    s_human = style("human", fontName="Rec-Casual", fontSize=10)
    s_sys = style("sys", fontSize=8.5, leading=11.5, textColor=HexColor(INK_2))
    s_detail = style("detail", fontName="Rec-Mono", fontSize=7.5, leading=10.5, textColor=HexColor(INK_2),
                     leftIndent=26, borderPadding=(4, 6, 4, 6), backColor=HexColor(PAPER), spaceBefore=3, spaceAfter=7)
    s_footer = style("footer", fontSize=7.5, leading=10, textColor=HexColor(INK_3), alignment=1)

    class Avatar(Flowable):
        def __init__(self, person: Person, size: float, fill: str | None = None):
            super().__init__()
            self.person, self.size, self.fill = person, size, fill

        def wrap(self, *_: Any) -> tuple[float, float]:
            return self.size, self.size

        def draw(self) -> None:
            draw_avatar(self.canv, 0, 0, self.size, self.person, self.fill)

    class Beside(Flowable):
        """An avatar at the top left of a paragraph: note headers and event lines. One too long for its
        page goes on in the next one, without repeating the avatar."""

        def __init__(self, avatar: Avatar, para: Paragraph, gap: float, keep: bool = False, first: bool = True):
            super().__init__()
            self.avatar, self.para, self.gap, self.first = avatar, para, gap, first
            self.keepWithNext = keep

        def split(self, avail_w: float, avail_h: float) -> list[Any]:
            if avail_h < self.avatar.size:
                return []
            parts = self.para.split(avail_w - self.avatar.size - self.gap, avail_h)
            if len(parts) < 2:
                return []
            return [Beside(self.avatar, parts[0], self.gap, first=self.first),
                    Beside(self.avatar, parts[1], self.gap, bool(self.keepWithNext), first=False)]

        def wrap(self, avail_w: float, avail_h: float) -> tuple[float, float]:
            _, self.ph = self.para.wrap(avail_w - self.avatar.size - self.gap, avail_h)
            self.h = max(self.ph, self.avatar.size)
            return avail_w, self.h

        def draw(self) -> None:
            if self.first:
                self.avatar.drawOn(self.canv, 0, self.h - self.avatar.size)
            offset = (self.avatar.size - self.ph) / 2 if self.ph < self.avatar.size else 0
            self.para.drawOn(self.canv, self.avatar.size + self.gap, self.h - self.ph - offset)

    class DaySeparator(Flowable):
        def __init__(self, text: str):
            super().__init__()
            self.text = text.upper()
            self.keepWithNext = True

        def wrap(self, avail_w: float, *_: Any) -> tuple[float, float]:
            self.w = avail_w
            return avail_w, 26

        def draw(self) -> None:
            c = self.canv
            c.setFont("Rec-Bold", 7)
            width = c.stringWidth(self.text, "Rec-Bold", 7) + 16
            c.setStrokeColor(HexColor(RULE))
            c.setLineWidth(0.6)
            c.line(0, 12, (self.w - width) / 2, 12)
            c.line((self.w + width) / 2, 12, self.w, 12)
            c.setFillColor(HexColor(INK_3))
            c.drawCentredString(self.w / 2, 9.5, self.text)

    topic = t.topic
    story: list[Any] = []
    brand = Person("connsect", "Connsect", "agent")
    story.append(Beside(Avatar(brand, 15, INK), Paragraph("CONNSECT · TOPIC TRANSCRIPT", s_kicker), 7))
    story.append(Paragraph(inline(topic["title"]), s_title))
    tone = {"open": "info", "stale": "warn", "closed": "neutral"}.get(topic["status"], "neutral")
    facts = [[Paragraph("TOPIC", s_label), Paragraph(f'<font face="Rec-Mono">{escape(topic["id"])}</font>'
                                                       f'  ·  <font color="{TONES[tone][0]}"><b>{topic["status"]}</b></font>', s_fact)]]
    facts += [[Paragraph(label.upper(), s_label), Paragraph(escape(clean(value)), s_fact)]
              for label, value in _header_facts(t) if label not in ("Topic", "Status")]
    for i, m in enumerate(topic["members"]):
        person = t.person(m)
        line = f"<b>{escape(clean(person.name))}</b>  <font color='{INK_3}'>{escape(_member_line(t, m))}</font>"
        facts.append([Paragraph("MEMBERS" if i == 0 else "", s_label), Beside(Avatar(person, 13), Paragraph(line, s_fact), 6)])
    table = Table(facts, colWidths=[24 * mm, None], hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
    story += [Spacer(0, 4), table]
    # Notes, the goal and the summary are Markdown, rendered as the topic window renders them.
    width = A4[0] - 36 * mm - 12  # reportlab's frame keeps 6 pt at each side
    rich = MarkdownFlow(clean, topic["members"])
    NOTE_INDENT = 30

    def boxed(text: str, back: str, border: str) -> Box:
        return Box(rich.render(text, s_agent, width - 18), pad=(9, 7, 9, 7), fill=back, border=border)

    if topic.get("goal"):
        story += [Paragraph("Goal", s_h2), boxed(topic["goal"], PAPER, RULE), Spacer(0, 6)]
    if topic.get("close_summary"):
        story += [Paragraph("Summary", s_h2), boxed(topic["close_summary"], TONES["success"][1], "#b7dfc7"), Spacer(0, 6)]
    story.append(Paragraph("Conversation", s_h2))

    last_day = None
    for i, e in enumerate(t.entries):
        local = t.local(e.at)
        new_day = local.date() != last_day
        if new_day:
            last_day = local.date()
            story.append(DaySeparator(day(local)))
        person = t.person(e.actor)
        if e.note:
            if new_day or not continues(t.entries, i):
                to = f"  ·  to {escape(clean(', '.join(e.to)))}" if e.to else ""
                head = (f'<font name="Rec-Bold" color="{INK}">{escape(clean(person.name))}</font>'
                        f"   {local:%H:%M}{to}")
                story.append(Beside(Avatar(person, 22), Paragraph(head, s_head), 8, keep=True))
            body = rich.render(e.text, s_human if person.kind == "human" else s_agent, width - NOTE_INDENT)
            story += [Indenter(left=NOTE_INDENT), *body, Indenter(left=-NOTE_INDENT), Spacer(0, 3.5)]
            continue
        who = "" if e.actor == "hub" else f"<b>{escape(clean(person.name))}</b> "
        color = TONES[e.tone][0] if e.tone in ("success", "warn", "danger") else INK_2
        line = f'<font color="{INK_3}">{local:%H:%M}</font>   {who}<font color="{color}">{inline(e.text)}</font>'
        story.append(Beside(Avatar(person, 12), Paragraph(line, s_sys), 8, keep=bool(e.detail)))
        story.append(Paragraph(inline(e.detail), s_detail) if e.detail else Spacer(0, 3))
    story += [Spacer(0, 14), Paragraph(escape(_footer(t)), s_footer)]

    title = clean(topic["title"])

    class Numbered(Canvas):
        """Footers need the page count, known only once every page is laid out."""

        def __init__(self, *args: Any, **kwargs: Any):
            super().__init__(*args, **kwargs)
            self._pages: list[dict[str, Any]] = []

        def showPage(self) -> None:
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            for state in self._pages:
                self.__dict__.update(state)
                self.setFont("Rec", 7.5)
                self.setFillColor(HexColor(INK_3))
                self.setStrokeColor(HexColor(RULE))
                self.setLineWidth(0.5)
                self.line(18 * mm, 13 * mm, A4[0] - 18 * mm, 13 * mm)
                self.drawString(18 * mm, 9 * mm, f"Connsect · {topic['id']} · {title[:70]}")
                self.drawRightString(A4[0] - 18 * mm, 9 * mm, f"{self._pageNumber} / {len(self._pages)}")
                super().showPage()
            super().save()

    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=20 * mm, title=title, author="Connsect", subject=f"Topic {topic['id']}",
                            creator=f"Connsect {__version__}")
    doc.build(story, canvasmaker=Numbered)
    return out.getvalue()
