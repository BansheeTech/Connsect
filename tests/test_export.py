import asyncio
from datetime import datetime, timezone

import pytest

from connsect import export
from connsect.hub import Hub, NotFound

START = datetime(2026, 12, 3, 22, 50, tzinfo=timezone.utc).timestamp()


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def setup():
    clock = Clock()
    hub = Hub(":memory:", clock=clock)
    ada, _ = hub.add_participant("ada", "human", "Ada Lovelace", can_approve=True)
    ops, _ = hub.add_participant("ops-agent", "agent", "Ops agent")
    outsider, _ = hub.add_participant("outsider", "agent")
    hub.open_topic(ada, "pricing-page-1203", "Pricing page", "Publish the new pricing page.", ["ops-agent"])
    asyncio.run(hub.wait(ops, "pricing-page-1203", 0))
    clock.now += 60
    hub.post_note(ada, "pricing-page-1203", "Deploy **today**, please 🚀", ["ops-agent"])
    clock.now += 60
    hub.post_note(ada, "pricing-page-1203", "Only /pricing.")
    clock.now += 20 * 60  # past midnight in Madrid
    hub.post_note(ops, "pricing-page-1203", "Deployed `8f3d21`.")
    hub.close_topic(ada, "pricing-page-1203", "Published.")
    return hub, ada, ops, outsider


def test_markdown_reads_like_the_topic(setup):
    hub, ada, *_ = setup
    md = export.markdown(export.build(hub, ada, "pricing-page-1203", "Europe/Madrid"))
    assert md.startswith("# Pricing page\n")
    assert "- **Members:** Ada Lovelace (person), Ops agent (agent)" in md
    assert "## Summary\n\nPublished." in md
    assert "**Ada Lovelace** · 23:51 · to Ops agent\n\nDeploy **today**, please 🚀" in md
    # The second note follows the first within five minutes, so it gets no header of its own.
    assert "please 🚀\n\nOnly /pricing." in md
    assert md.index("### Thursday, 3 December 2026") < md.index("### Friday, 4 December 2026") < md.index("Deployed")
    assert "- *23:50* · **Ops agent** joined" in md
    assert "Times in Europe/Madrid." in md


def test_pdf_is_a_document(setup):
    hub, ada, *_ = setup
    body = export.pdf(export.build(hub, ada, "pricing-page-1203", "Europe/Madrid"))
    assert body.startswith(b"%PDF") and b"/Type /Page" in body


def render(text: str) -> list:
    from reportlab.lib.styles import ParagraphStyle

    export._register_fonts()
    base = ParagraphStyle("note", fontName="Rec", fontSize=9.5, leading=13.5)
    return export.MarkdownFlow(lambda s: s, ["ops-agent"]).render(text, base, 400)


def paragraphs(flow: list) -> list[str]:
    from reportlab.platypus import Paragraph

    return [f.text for f in flow if isinstance(f, Paragraph)]


def test_pdf_notes_render_markdown_like_the_topic_window():
    from reportlab.platypus import Paragraph, Preformatted, Table

    from connsect.box import Box

    flow = render("## Report\n\n- **one**\n- two\n\n```\nnpm run build\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n> quoted")
    texts = paragraphs(flow)
    assert texts[0] == "Report" and texts[1] == "<b>one</b>" and texts[2] == "two"
    boxes = [f for f in flow if isinstance(f, Box)]
    assert [type(b.content[0]) for b in boxes] == [Preformatted, Table, Paragraph]  # code, table and quote


PROSE = "The tests ran twice with the same result, and these numbers come from the second run. " * 6
LINES = "\n".join(f"line {i}" for i in range(300))


@pytest.mark.parametrize("text", [
    "# Findings\n\n" + "\n\n".join(f"{i}. {PROSE}" for i in range(30)),
    PROSE * 20,
    f"```\n{LINES}\n```",
    "- in a list\n\n  ```\n" + "\n".join(f"  {line}" for line in LINES.splitlines()) + "\n  ```",
    "> " + "\n>\n> ".join([PROSE] * 30),
    "> > " + "\n> >\n> > ".join([PROSE] * 30),
    f"| a | b |\n|---|---|\n| {PROSE * 12} | x |",
    f"| {PROSE * 12} | b |\n|---|---|\n| 1 | 2 |",
    "|" + "a|" * 60 + "\n|" + "---|" * 60 + "\n|" + "b|" * 60,
], ids=["long", "paragraph", "code", "code-in-list", "quote", "nested-quote", "cell", "header-cell", "columns"])
def test_pdf_blocks_longer_than_a_page_go_on_in_the_next(setup, text):
    hub, ada, ops, _ = setup
    hub.open_topic(ada, "long-1", "Long", text, ["ops-agent"])
    hub.post_note(ops, "long-1", text)
    hub.close_topic(ada, "long-1", text)
    assert export.pdf(export.build(hub, ada, "long-1")).startswith(b"%PDF")


def test_pdf_event_lines_longer_than_a_page_go_on_in_the_next(setup):
    hub, ada, ops, _ = setup
    hub.open_topic(ada, "long-2", "Long", "", ["ops-agent"])
    hub.ask_question(ops, "long-2", "ada", PROSE * 20, ["yes", "no"])
    hub.create_task(ops, "long-2", PROSE * 20, [{"description": "a", "verify": "b"}])
    assert export.pdf(export.build(hub, ada, "long-2")).startswith(b"%PDF")


@pytest.mark.parametrize("lines", range(40, 75))
def test_pdf_blocks_about_as_tall_as_a_page_fit(setup, lines):
    hub, ada, *_ = setup
    hub.open_topic(ada, "edge", "Edge", "```\n" + "\n".join(["x"] * lines) + "\n```")
    hub.post_note(ada, "edge", "\n".join(["> word"] * lines))
    assert export.pdf(export.build(hub, ada, "edge")).startswith(b"%PDF")


def test_a_box_split_over_pages_keeps_all_its_content():
    from connsect.box import Box

    [box] = render(f"```\n{LINES}\n```")
    pieces = []
    while box:
        head, *rest = box.split(400, 200) if box.wrap(400, 200)[1] > 200 else [box]
        assert head.wrap(400, 200)[1] <= 200 and isinstance(head, Box)
        pieces += ["".join(line) for line in head.content[0].lines]
        box = rest[0] if rest else None
    assert pieces == LINES.splitlines()


def test_pdf_links_show_where_they_go():
    [text] = paragraphs(render("See [the docs](https://example.com/docs), <https://example.com/a> and https://example.com/b."))
    assert '<a href="https://example.com/docs"' in text and "(https://example.com/docs)" in text
    # An address shown as the link's own text is not repeated, and a bare one becomes a link.
    assert "(https://example.com/a)" not in text and '<a href="https://example.com/b"' in text
    assert text.endswith("</a>.")
    [mail] = paragraphs(render("[me](mailto:ops@example.com)"))
    assert "(ops@example.com)" in mail


def test_pdf_notes_never_pass_markup_through():
    [text] = paragraphs(render('<b onclick="x">hi</b> [bad](javascript:alert(1)) ![pixel](https://example.com/p.png)'))
    assert "&lt;b onclick" in text and "javascript" in text and 'href="javascript' not in text
    assert '<a href="https://example.com/p.png"' in text and "<img" not in text


def test_pdf_marks_only_members_mentions():
    [text] = paragraphs(render("@ops-agent and @stranger, ops@example.com, https://example.com/u/@ops-agent"))
    assert text.count("<b>@ops-agent</b>") == 1
    assert "@stranger" in text and "<b>@stranger" not in text
    assert 'href="https://example.com/u/@ops-agent"' in text


def test_pdf_with_rich_notes_is_a_document(setup):
    hub, ada, ops, _ = setup
    hub.open_topic(ada, "report-1", "Report", "**Ship** it:\n\n- one\n- two", ["ops-agent"])
    hub.post_note(ops, "report-1", "## Done\n\n| step | ok |\n|---|---|\n| build | yes |\n\n```\nlong " + "x" * 300 + "\n```")
    body = export.pdf(export.build(hub, ada, "report-1"))
    assert body.startswith(b"%PDF")


def test_only_members_and_approvers_export(setup):
    hub, ada, ops, outsider = setup
    assert export.build(hub, ops, "pricing-page-1203").topic["id"] == "pricing-page-1203"
    with pytest.raises(NotFound):  # outsiders do not learn that the topic exists
        export.build(hub, outsider, "pricing-page-1203")


def test_unknown_time_zone_falls_back_to_utc(setup):
    hub, ada, *_ = setup
    t = export.build(hub, ada, "pricing-page-1203", "Mars/Olympus")
    assert t.tz_name == "UTC"


def test_sigils_match_the_web_ui():
    # Standard FNV-1a vectors: the web UI hashes the same way.
    assert export.fnv("") == 0x811C9DC5 and export.fnv("a") == 0xE40C292C
    assert export.initials("Claude (laptop)") == "CL" and export.initials("ada") == "A"
    cells = export.sigil("ops-agent")
    assert len(cells) == 25 and all(row[:2] == row[4:2:-1] for row in (cells[i:i + 5] for i in range(0, 25, 5)))
