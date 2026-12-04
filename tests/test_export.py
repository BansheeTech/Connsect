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
