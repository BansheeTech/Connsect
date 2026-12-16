import asyncio

import pytest

from connsect.hub import Conflict, Forbidden, Hub, HubError, NotFound


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def hub(clock: Clock) -> Hub:
    return Hub(":memory:", clock=clock)


@pytest.fixture
def people(hub: Hub):
    claude, _ = hub.add_participant("claude", "agent", roles=["code"])
    hermes, _ = hub.add_participant("hermes", "agent", roles=["ops"])
    deepseek, _ = hub.add_participant("deepseek", "agent")
    owner, _ = hub.add_participant("owner", "human", can_approve=True)
    return claude, hermes, deepseek, owner


def steps(*descriptions, approval=()):
    return [{"description": d, "verify": f"check {d}", "needs_approval": i + 1 in approval}
            for i, d in enumerate(descriptions)]


def types(events):
    return [e["type"] for e in events]


def test_token_authenticates_and_is_stored_hashed(hub: Hub):
    p, token = hub.add_participant("claude", "agent")
    assert hub.authenticate(token).id == "claude"
    assert token not in str(hub.db.execute("SELECT * FROM participants").fetchall()[0][:])
    with pytest.raises(Forbidden):
        hub.authenticate("cs_wrong")
    with pytest.raises(HubError):
        hub.add_participant("bot", "agent", can_approve=True)


def test_open_topic_auto_acknowledges_members(hub: Hub, people):
    claude, hermes, _, _ = people
    hub.open_topic(claude, "deploy-1203", "Deploy", "ship it", ["hermes"])
    events = hub.fetch_events(hermes, "deploy-1203")
    assert types(events) == ["topic.opened"]
    # hermes reading the topic is the acknowledgement: claude is told without any LLM message
    assert types(hub.fetch_events(claude, "deploy-1203")) == ["member.joined"]
    # cursors are per scope: nothing new for hermes on this topic
    assert hub.fetch_events(hermes, "deploy-1203") == []


def test_non_members_cannot_see_topics(hub: Hub, people):
    claude, _, deepseek, owner = people
    hub.open_topic(claude, "private", "Private", members=["hermes"])
    with pytest.raises(NotFound):
        hub.topic_status(deepseek, "private")
    assert hub.topic_status(owner, "private")["topic"]["id"] == "private"  # approvers see everything


def test_task_lifecycle_with_review(hub: Hub, people):
    claude, hermes, _, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    task = hub.create_task(claude, "tp", "Build and deploy", steps("build", "deploy"), assignee="hermes")
    assert task["status"] == "queued"
    with pytest.raises(Forbidden):
        hub.claim_task(claude, task["id"])  # assigned to hermes
    claimed = hub.claim_task(hermes)["task"]
    assert claimed["id"] == task["id"] and claimed["status"] == "in_progress"

    with pytest.raises(HubError, match="no step 3"):
        hub.report_progress(hermes, task["id"], [{"id": 3, "status": "done", "evidence": "x"}])
    with pytest.raises(HubError, match="needs evidence"):
        hub.report_progress(hermes, task["id"], [{"id": 1, "status": "done"}])
    with pytest.raises(Forbidden):
        hub.report_progress(claude, task["id"], [{"id": 1, "status": "done", "evidence": "x"}])

    hub.report_progress(hermes, task["id"], [{"id": 1, "status": "done", "evidence": "build ok"}])
    result = hub.report_progress(hermes, task["id"], [{
        "id": 2, "status": "done", "evidence": "HTTP 200, serves abc123",
        "effects": [{"action": "deploy", "target": "prod", "before": "9f8e", "after": "abc123",
                     "undo": "redeploy 9f8e"}],
    }], summary="Built and deployed abc123; the home answers 200.")
    assert result["status"] == "review"
    assert result["steps"][1]["effects"][0]["undo"] == "redeploy 9f8e"

    with pytest.raises(Forbidden):
        hub.review_task(hermes, task["id"], True)
    with pytest.raises(HubError):
        hub.review_task(claude, task["id"], False)  # rejecting needs a note
    back = hub.review_task(claude, task["id"], False, "the home still serves the old commit")
    assert back["status"] == "in_progress"
    hub.report_progress(hermes, task["id"], [{"id": 2, "status": "done", "evidence": "purged, now abc123"}])
    assert hub.review_task(claude, task["id"], True)["status"] == "done"

    status = hub.topic_status(claude, "tp")
    assert status["recent_effects"][0]["after"] == "abc123"
    assert status["waiting_on"] == []


def test_effects_must_be_undoable(hub: Hub, people):
    claude, hermes, _, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    task = hub.create_task(claude, "tp", "x", steps("deploy"))
    hub.claim_task(hermes, task["id"])
    with pytest.raises(Exception):
        hub.report_progress(hermes, task["id"], [{"id": 1, "status": "done", "evidence": "ok",
                                                  "effects": [{"action": "deploy", "target": "prod"}]}])


def test_role_routing(hub: Hub, people):
    claude, hermes, deepseek, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes", "deepseek"])
    task = hub.create_task(claude, "tp", "purge cache", steps("purge"), role="ops")
    assert hub.claim_task(deepseek) == {"task": None, "message": "no queued task for you"}
    assert hub.claim_task(hermes)["task"]["id"] == task["id"]


def test_steps_needing_approval_wait_for_a_human(hub: Hub, people):
    claude, hermes, _, owner = people
    hub.open_topic(claude, "dns", "DNS", members=["hermes"])
    task = hub.create_task(claude, "dns", "Move DNS", steps("change record", approval=[1]), assignee="hermes")
    hub.claim_task(hermes, task["id"])
    with pytest.raises(Forbidden, match="needs a human approval"):
        hub.report_progress(hermes, task["id"], [{"id": 1, "status": "in_progress"}])
    req = hub.request_approval(hermes, task["id"], 1, "set A record of www to 1.2.3.4")
    assert "approval.requested" in types(hub.fetch_events(owner))
    with pytest.raises(Forbidden):
        hub.decide_approval(claude, req["approval_id"], True)  # agents never approve
    hub.decide_approval(owner, req["approval_id"], True, "go")
    done = hub.report_progress(hermes, task["id"], [{"id": 1, "status": "done", "evidence": "dig shows 1.2.3.4"}],
                               summary="www points to 1.2.3.4")
    assert done["status"] == "review"


def test_a_step_whose_approval_was_denied_can_be_skipped(hub: Hub, people):
    claude, hermes, _, owner = people
    hub.open_topic(claude, "cron", "Crons", members=["hermes"])
    task = hub.create_task(claude, "cron", "Tidy the crons", steps("list them", "pause the nightly job",
                                                                   "write it down", approval=[2]), assignee="hermes")
    hub.claim_task(hermes, task["id"])
    hub.report_progress(hermes, task["id"], [{"id": 1, "status": "done", "evidence": "4 crons listed"}])
    # Neither a step without approval nor one still waiting for a decision can be skipped.
    with pytest.raises(Forbidden, match="cannot be skipped"):
        hub.report_progress(hermes, task["id"], [{"id": 3, "status": "skipped", "evidence": "not needed"}])
    req = hub.request_approval(hermes, task["id"], 2, "pause the nightly job")
    with pytest.raises(Forbidden, match="cannot be skipped"):
        hub.report_progress(hermes, task["id"], [{"id": 2, "status": "skipped", "evidence": "not needed"}])

    hub.decide_approval(owner, req["approval_id"], False, "keep it running")
    denied = next(e for e in hub.fetch_events(hermes, "cron") if e["type"] == "approval.decided")
    assert "skipped" in denied["data"]["next"]
    with pytest.raises(Forbidden, match="needs a human approval"):
        hub.report_progress(hermes, task["id"], [{"id": 2, "status": "done", "evidence": "paused"}])
    with pytest.raises(HubError, match="reason"):
        hub.report_progress(hermes, task["id"], [{"id": 2, "status": "skipped"}])
    result = hub.report_progress(hermes, task["id"], [
        {"id": 2, "status": "skipped", "evidence": "approval denied: keep it running"},
        {"id": 3, "status": "done", "evidence": "crons.md updated"},
    ], summary="Listed and documented the crons; the nightly job stays, as asked.")
    assert result["status"] == "review"
    assert [s["status"] for s in result["steps"]] == ["done", "skipped", "done"]


def test_one_open_question_with_closed_options(hub: Hub, people):
    claude, hermes, _, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    with pytest.raises(HubError):
        hub.ask_question(hermes, "tp", "claude", "Full build?", ["yes"])
    q = hub.ask_question(hermes, "tp", "claude", "Full build or upload only?", ["full build", "upload only"])
    with pytest.raises(Conflict):
        hub.ask_question(hermes, "tp", "claude", "Another?", ["a", "b"])
    with pytest.raises(Forbidden):
        hub.answer_question(hermes, q["question_id"], "1")
    with pytest.raises(HubError):
        hub.answer_question(claude, q["question_id"], "something else")
    assert hub.answer_question(claude, q["question_id"], "2")["answer"] == "upload only"
    hub.ask_question(hermes, "tp", "claude", "Now another", ["a", "b"])  # allowed again


def test_a_question_is_withdrawn_or_turned_down(hub: Hub, people):
    claude, hermes, deepseek, owner = people
    hub.open_topic(claude, "tp", "T", members=["hermes", "deepseek"])
    hub.fetch_events(claude, "tp")
    hub.fetch_events(hermes, "tp")

    # The asker withdraws it: the addressee is told, and the asker may ask again.
    q = hub.ask_question(hermes, "tp", "claude", "Full build?", ["yes", "no"])
    with pytest.raises(Forbidden):
        hub.cancel_question(deepseek, q["question_id"])  # neither end of it, nor an approver
    assert hub.cancel_question(hermes, q["question_id"], "found it in the logs")["status"] == "cancelled"
    told = [e for e in hub.fetch_events(claude, "tp") if e["type"] == "question.cancelled"]
    assert told and told[0]["data"]["reason"] == "found it in the logs"
    with pytest.raises(Conflict):
        hub.answer_question(claude, q["question_id"], "yes")
    with pytest.raises(Conflict):
        hub.cancel_question(hermes, q["question_id"])

    # The addressee turns it down: the asker is told instead of getting an answer.
    q = hub.ask_question(hermes, "tp", "claude", "Purge the cache?", ["yes", "no"])
    hub.cancel_question(claude, q["question_id"], "not my call")
    assert "question.cancelled" in types(hub.fetch_events(hermes, "tp"))

    # A human approver can clear it too, and both ends hear of it.
    q = hub.ask_question(hermes, "tp", "claude", "Rotate the logs?", ["yes", "no"])
    hub.cancel_question(owner, q["question_id"])
    assert "question.cancelled" in types(hub.fetch_events(hermes, "tp"))
    assert "question.cancelled" in types(hub.fetch_events(claude, "tp"))
    assert hub.topic_status(owner, "tp")["open_questions"] == []
    with pytest.raises(NotFound):
        hub.cancel_question(owner, 999)


def test_majority_vote(hub: Hub, people):
    claude, hermes, deepseek, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes", "deepseek"])
    prop = hub.propose(claude, "tp", "Which cache strategy?", ["purge all", "purge paths"])
    hub.vote(claude, prop["proposal_id"], "purge paths")
    with pytest.raises(Conflict):
        hub.vote(claude, prop["proposal_id"], "purge all")
    result = hub.vote(deepseek, prop["proposal_id"], "purge paths", "smaller blast radius")
    assert result["status"] == "decided" and result["outcome"] == "purge paths"
    assert "proposal.closed" in types(hub.fetch_events(hermes))


def test_human_policy_vote(hub: Hub, people):
    claude, _, _, owner = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    prop = hub.propose(claude, "tp", "Ship today?", ["yes", "no"], policy="human")
    assert hub.vote(claude, prop["proposal_id"], "yes")["status"] == "open"  # advisory
    assert hub.vote(owner, prop["proposal_id"], "no")["outcome"] == "no"


def test_settings_change_only_by_human_approver(hub: Hub, people):
    claude, _, _, owner = people
    hub.open_topic(claude, "tp", "T", settings={"check_interval_s": 120})
    with pytest.raises(Forbidden):
        hub.update_topic_settings(claude, "tp", {"check_interval_s": 600})
    view = hub.update_topic_settings(owner, "tp", {"check_interval_s": 60})
    assert view["settings"]["check_interval_s"] == 60


def test_message_cap_stops_agent_loops(hub: Hub, people):
    claude, _, _, owner = people
    hub.open_topic(claude, "tp", "T", members=["hermes"], settings={"max_messages_per_participant": 5})
    for i in range(5):
        hub.post_note(claude, "tp", f"msg {i}")
    with pytest.raises(Forbidden, match="cap"):
        hub.post_note(claude, "tp", "one more")
    hub.post_note(owner, "tp", "humans are not capped")


def test_mentions_limit_the_audience(hub: Hub, people):
    claude, hermes, deepseek, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes", "deepseek"])
    hub.fetch_events(hermes, "tp")
    hub.fetch_events(deepseek, "tp")
    hub.post_note(claude, "tp", "hermes only", mentions=["hermes"])
    assert "note" in types(hub.fetch_events(hermes, "tp"))
    assert "note" not in types(hub.fetch_events(deepseek, "tp"))


def test_lease_expiry_requeues_and_silence_is_reported(hub: Hub, people, clock: Clock):
    claude, hermes, _, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes"], settings={"lease_s": 60, "heartbeat_timeout_s": 30})
    hub.fetch_events(hermes, "tp")
    task = hub.create_task(claude, "tp", "x", steps("a"))
    hub._touch(hermes)
    hub.claim_task(hermes, task["id"])
    clock.now += 61
    hub._touch(claude)
    hub.sweep()
    assert hub.get_task(claude, task["id"])["status"] == "queued"
    assert {"task.lease_expired", "member.silent"} <= set(types(hub.fetch_events(claude, "tp")))


def test_close_needs_reviewed_tasks_and_summary(hub: Hub, people):
    claude, hermes, _, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    hub.create_task(claude, "tp", "x", steps("a"))
    with pytest.raises(Conflict, match="still open"):
        hub.close_topic(claude, "tp", "done")
    # a member that is not the creator may close, but never cancel open tasks
    with pytest.raises(Conflict, match="only the topic's creator"):
        hub.close_topic(hermes, "tp", "done", cancel_open_tasks=True)
    closed = hub.close_topic(claude, "tp", "cancelled, not needed", cancel_open_tasks=True)
    assert closed["status"] == "closed"
    with pytest.raises(Conflict):
        hub.post_note(claude, "tp", "after close")


def test_members_close_topics_unless_an_approver_takes_that_away(hub: Hub, people):
    claude, hermes, deepseek, owner = people
    hub.open_topic(owner, "chat", "Chat", members=["claude", "hermes"])
    assert claude.can_close and claude.public()["can_close"]
    hermes = hub.set_capabilities(owner, "hermes", can_close=False)
    with pytest.raises(Forbidden, match="allowed to close"):
        hub.close_topic(hermes, "chat", "done")
    with pytest.raises(NotFound):
        hub.close_topic(deepseek, "chat", "done")  # not a member
    closed = hub.close_topic(claude, "chat", "goal reached")
    assert closed["status"] == "closed" and closed["close_summary"] == "goal reached"


def test_approver_reopens_a_closed_topic_with_a_reason(hub: Hub, people, clock: Clock):
    claude, hermes, _, owner = people
    hub.open_topic(claude, "tp", "T", members=["hermes"], settings={"max_duration_s": 3600})
    hub.fetch_events(hermes, "tp")
    task = hub.create_task(claude, "tp", "x", steps("a"))
    hub.ask_question(claude, "tp", "hermes", "Which one?", ["a", "b"])
    with pytest.raises(Conflict, match="not closed"):
        hub.reopen_topic(owner, "tp", "still open")
    hub.close_topic(claude, "tp", "stopped early", cancel_open_tasks=True)
    clock.now += 7200  # long past the topic's first maximum duration

    with pytest.raises(Forbidden, match="human approver"):
        hub.reopen_topic(claude, "tp", "I want it back")  # its creator, but an agent
    with pytest.raises(HubError, match="reason"):
        hub.reopen_topic(owner, "tp", "  ")
    view = hub.reopen_topic(owner, "tp", " The bug came back ")
    assert view["status"] == "open" and view["closed_at"] is None and view["close_summary"] is None
    assert "tp" in hub.listening_topics(hermes)

    # the history keeps the closing, and the members hear why it opened again
    events = hub.fetch_events(hermes, "tp")
    assert types(events)[-2:] == ["topic.closed", "topic.reopened"]
    assert events[-1]["data"] == {"reason": "The bug came back"} and events[-1]["actor"] == "owner"
    # what closing cancelled stays cancelled
    assert hub.get_task(owner, task["id"])["status"] == "cancelled"
    assert not hub.my_work(hermes)["questions_for_me"]

    # the maximum duration counts again from the reopening, also after a settings change
    hub.post_note(hermes, "tp", "on it")
    hub.update_topic_settings(owner, "tp", {"max_duration_s": 7200})
    clock.now += 3600
    hub.sweep()
    assert hub.topic_status(owner, "tp")["topic"]["status"] == "open"
    clock.now += 3601
    hub.sweep()
    assert hub.topic_status(owner, "tp")["topic"]["status"] == "stale"


def test_approver_deletes_a_closed_topic_for_good(hub: Hub, people):
    claude, hermes, _, owner = people
    ada, _ = hub.add_participant("ada", "human")
    hub.open_topic(claude, "other", "Other", members=["hermes"])
    kept = hub.add_file_bytes(claude, "other", "same.txt", b"shared twice")
    hub.open_topic(claude, "tp", "T", members=["hermes", "ada"])
    hub.fetch_events(hermes, "tp")
    task = hub.create_task(claude, "tp", "x", steps("a", approval=(1,)))
    hub.request_approval(claude, task["id"], 1, "it is external")
    hub.ask_question(claude, "tp", "hermes", "Which one?", ["a", "b"])
    hub.propose(claude, "tp", "Which cache?", ["a", "b"])
    hub.add_file_bytes(claude, "tp", "same.txt", b"shared twice")
    only = hub.add_file_bytes(claude, "tp", "only.txt", b"only here")
    gone = hub.files.path(only["sha256"])
    link = hub.download_link(claude, only["id"])["secret"]
    with pytest.raises(Conflict, match="close it before"):
        hub.delete_topic(owner, "tp")
    hub.close_topic(claude, "tp", "done", cancel_open_tasks=True)
    with pytest.raises(Forbidden, match="human approver"):
        hub.delete_topic(claude, "tp")  # its creator, but an agent
    with pytest.raises(Forbidden, match="human approver"):
        hub.delete_topic(ada, "tp")  # a member, but not an approver
    hub.fetch_events(hermes)
    before = hub.head_seq()

    assert hub.delete_topic(owner, "tp") == {"topic_id": "tp", "deleted": True}
    for table in ("tasks", "questions", "approvals", "proposals", "events", "files", "topic_members"):
        rows = hub.db.execute(f"SELECT 1 FROM {table} WHERE topic_id = 'tp'").fetchall()
        assert not rows, table
    assert not hub.db.execute("SELECT 1 FROM cursors WHERE scope = 'tp'").fetchall()
    with pytest.raises(NotFound):
        hub.topic_status(owner, "tp")
    with pytest.raises(NotFound):
        hub.delete_topic(owner, "tp")
    with pytest.raises(NotFound):
        hub.take_link(link, "download")
    # content goes from the disk unless another topic still shares it
    assert not gone.exists() and hub.read_file(claude, kept["id"])["text"] == "shared twice"
    assert [t["id"] for t in hub.list_topics(owner, include_closed=True)] == ["other"]

    # the trace says what, who and when; approvers and the people in it see it, agents do not
    for person in (owner, ada):
        events, _ = hub.events_after(person, before)
        assert types(events) == ["topic.deleted"]
        assert events[0]["topic"] is None and events[0]["actor"] == "owner" and events[0]["data"] == {"topic_id": "tp"}
    assert hub.fetch_events(hermes) == []

    # its id is free again, and the new topic starts empty
    hub.open_topic(claude, "tp", "Again", members=["hermes"])
    assert types(hub.fetch_events(hermes, "tp")) == ["topic.opened"]
    assert hub.topic_status(owner, "tp")["tasks"] == []


def test_a_deleted_topic_leaves_no_text_in_the_database_files(tmp_path):
    hub = Hub(str(tmp_path / "hub.db"))
    owner, _ = hub.add_participant("owner", "human", can_approve=True)
    hub.open_topic(owner, "tp", "T")
    for i in range(50):
        hub.post_note(owner, "tp", f"pineapple {i} " * 40)
    hub.close_topic(owner, "tp", "done")

    def holds_text() -> bool:
        return any(b"pineapple" in f.read_bytes() for f in tmp_path.glob("hub.db*"))

    assert holds_text()
    hub.delete_topic(owner, "tp")
    assert not holds_text()


def test_approver_edits_agent_roles_on_the_go(hub: Hub, people):
    claude, hermes, _, owner = people
    hub.open_topic(owner, "ops", "Ops", members=["claude", "hermes"])
    task = hub.create_task(owner, "ops", "deploy", steps("a"), role="deploy")
    with pytest.raises(Forbidden):
        hub.claim_task(hermes, task["id"])
    hermes = hub.set_capabilities(owner, "hermes", roles=["ops", " Deploy ", "deploy"])
    assert hermes.roles == ("deploy", "ops")
    hub.claim_task(hermes, task["id"])
    assert hub.get_task(owner, task["id"])["claimed_by"] == "hermes"
    assert hub.set_capabilities(owner, "hermes", roles=[]).roles == ()
    with pytest.raises(Forbidden):
        hub.set_capabilities(claude, "claude", roles=["ops"])  # an agent cannot grant itself anything
    with pytest.raises(Forbidden):
        hub.set_capabilities(owner, "owner", can_close=False)  # people are not edited here
    with pytest.raises(HubError, match="role"):
        hub.set_capabilities(owner, "hermes", roles=["no spaces"])


def test_wait_wakes_up_on_new_event(hub: Hub, people):
    claude, hermes, _, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    hub.fetch_events(hermes, "tp")

    async def scenario():
        waiter = asyncio.create_task(hub.wait(hermes, "tp", timeout_s=10))
        await asyncio.sleep(0.05)
        hub.post_note(claude, "tp", "ping")
        return await asyncio.wait_for(waiter, 2)

    events = asyncio.run(scenario())
    assert types(events) == ["note"]
    assert asyncio.run(hub.wait(hermes, "tp", timeout_s=0)) == []


def test_wait_wakes_up_on_an_event_from_another_thread(people, tmp_path):
    """MCP tools run in worker threads: their events must end a wait at once, not at the next sweep."""
    import threading
    import time

    hub = Hub(str(tmp_path / "hub.db"))  # a file, so the worker thread shares it
    claude, _ = hub.add_participant("claude", "agent")
    hermes, _ = hub.add_participant("hermes", "agent")
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    hub.fetch_events(hermes)

    async def wait_and_post():
        threading.Timer(0.2, lambda: hub.post_note(claude, "tp", "from a thread")).start()
        started = time.monotonic()
        events = await hub.wait(hermes, timeout_s=4)
        return events, time.monotonic() - started

    events, took = asyncio.run(wait_and_post())
    assert types(events) == ["note"]
    assert took < 1.5, f"the wait ended after {took:.1f} s, at a sweep instead of at the event"


def test_agents_keep_listening_until_the_topic_closes(hub: Hub, people):
    claude, hermes, _, owner = people
    hub.open_topic(owner, "stay", "Stay", members=["claude", "hermes"])
    hub.open_topic(owner, "go", "Go", members=["hermes"], settings={"keep_listening": False})
    assert hub.listening_topics(hermes) == ["stay"]
    assert hub.listening_topics(owner) == []
    hub.close_topic(owner, "stay", "done")
    assert hub.listening_topics(claude) == []


def test_topics_opened_before_a_new_setting_show_its_default(hub: Hub, people):
    owner = people[3]
    hub.open_topic(owner, "old", "Old")
    hub.db.execute("UPDATE topics SET settings = json_remove(settings, '$.keep_listening') WHERE id = 'old'")
    assert hub.topic_status(owner, "old")["topic"]["settings"]["keep_listening"] is True


def test_sessions_are_for_humans_and_expire(hub: Hub, clock: Clock):
    _, agent_token = hub.add_participant("bot", "agent")
    _, human_token = hub.add_participant("ana", "human")
    with pytest.raises(Forbidden):
        hub.create_session(agent_token)
    p, secret, _ = hub.create_session(human_token, ttl_s=60)
    assert hub.authenticate_session(secret).id == "ana"
    clock.now += 61
    with pytest.raises(Forbidden):
        hub.authenticate_session(secret)
    _, secret2, _ = hub.create_session(human_token)
    hub.end_session(secret2)
    with pytest.raises(Forbidden):
        hub.authenticate_session(secret2)


def test_events_after_does_not_move_cursors_and_history_pages(hub: Hub, people):
    claude, hermes, _, owner = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    for i in range(5):
        hub.post_note(claude, "tp", f"n{i}")
    events, last = hub.events_after(owner, 0)
    assert [e["type"] for e in events][:2] == ["topic.opened", "note"]
    again, _ = hub.events_after(owner, 0)
    assert len(again) == len(events)  # nothing consumed
    assert hub.events_after(owner, last)[0] == []
    own, _ = hub.events_after(claude, 0, "tp")
    assert "note" in types(own)  # a UI shows your own messages too
    history = hub.topic_history(hermes, "tp", limit=3)
    assert [e["data"].get("text") for e in history] == ["n2", "n3", "n4"]
    older = hub.topic_history(hermes, "tp", before=history[0]["seq"], limit=10)
    assert older[0]["type"] == "topic.opened" and older[-1]["data"]["text"] == "n1"


def finish(hub: Hub, worker, task_id: int) -> None:
    hub.claim_task(worker, task_id)
    hub.report_progress(worker, task_id, [{"id": 1, "status": "done", "evidence": "ok"}], summary="done")


def test_finishing_a_task_needs_a_summary_and_status_stays_short(hub: Hub, people):
    claude, hermes, _, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    task = hub.create_task(claude, "tp", "Check", steps("crawl", "compare"), assignee="hermes")
    hub.claim_task(hermes, task["id"])
    long_log = "200 OK\n" * 500
    hub.report_progress(hermes, task["id"], [{"id": 1, "status": "done", "evidence": long_log}])
    with pytest.raises(HubError, match="summary"):
        hub.report_progress(hermes, task["id"], [{"id": 2, "status": "done", "evidence": "same as before"}])
    hub.report_progress(hermes, task["id"], [{"id": 2, "status": "done", "evidence": "same as before"}],
                        note="6864 pages checked, none missing")  # older clients only send a note
    review = hub.my_work(claude)["to_review"][0]
    assert review["summary"] == "6864 pages checked, none missing"
    shown = hub.topic_status(claude, "tp")["tasks"][0]
    assert len(shown["steps"][0]["evidence"]) < 200 and shown["steps"][0]["evidence"].endswith("…")
    assert hub.get_task(claude, task["id"])["steps"][0]["evidence"] == long_log.strip()


def test_cancelled_tasks_show_their_unfinished_steps_as_cancelled(hub: Hub, people):
    claude, hermes, _, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    task = hub.create_task(claude, "tp", "Two steps", steps("one", "two"), assignee="hermes")
    hub.claim_task(hermes, task["id"])
    hub.report_progress(hermes, task["id"], [{"id": 1, "status": "done", "evidence": "ok"}])
    cancelled = hub.cancel_task(claude, task["id"], "not needed any more")
    assert [s["status"] for s in cancelled["steps"]] == ["done", "cancelled"]
    assert [s["status"] for s in hub.topic_status(claude, "tp")["tasks"][0]["steps"]] == ["done", "cancelled"]


def test_people_choose_their_name_and_agents_see_it(hub: Hub, people):
    claude, hermes, _, owner = people
    assert hub.set_display_name(owner, "owner", "  Ada   Lovelace ").display_name == "Ada Lovelace"
    with pytest.raises(Forbidden):
        hub.set_display_name(claude, "owner", "Someone else")
    with pytest.raises(HubError):
        hub.set_display_name(owner, "owner", " ")
    hub.open_topic(owner, "tp", "T", members=["claude"])
    hub.post_note(owner, "tp", "hi")
    note = [e for e in hub.fetch_events(claude, "tp") if e["type"] == "note"][0]
    assert (note["actor"], note["actor_name"]) == ("owner", "Ada Lovelace")


def test_agents_count_as_listening_between_two_waits(hub: Hub, people, clock: Clock):
    claude, hermes, _, _ = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    asyncio.run(hub.wait(hermes, "tp", timeout_s=0))
    presence = lambda: {p["id"]: p for p in hub.list_participants()}["hermes"]  # noqa: E731
    assert presence()["listening"]
    waited = presence()["listened_at"]
    clock.now += 61
    assert not presence()["listening"]
    assert presence()["listened_at"] == waited  # since when it stopped, for the topic's warning
    assert {p["id"]: p for p in hub.list_participants()}["claude"]["listened_at"] is None


def test_agents_create_tasks_and_a_human_must_accept_when_required(hub: Hub, people):
    claude, hermes, _, owner = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    task = hub.create_task(claude, "tp", "deploy", steps("deploy"), requires_human_review=True)
    assert task["requires_human_review"] is True
    finish(hub, hermes, task["id"])
    # the agent that asked for it does not get it to review; the approver does
    assert hub.my_work(claude)["to_review"] == []
    assert [t["id"] for t in hub.my_work(owner)["to_review"]] == [task["id"]]
    assert hub.topic_status(claude, "tp")["waiting_on"] == [{"who": "a human approver", "what": f"review task {task['id']}"}]
    with pytest.raises(Forbidden, match="human approver"):
        hub.review_task(claude, task["id"], True)
    assert hub.review_task(claude, task["id"], False, "home still old")["status"] == "in_progress"
    hub.report_progress(hermes, task["id"], [{"id": 1, "status": "done", "evidence": "fixed"}])
    assert hub.review_task(owner, task["id"], True)["status"] == "done"


def test_topic_can_require_human_review_for_every_task(hub: Hub, people):
    claude, hermes, _, owner = people
    hub.open_topic(claude, "tp", "T", members=["hermes"], settings={"require_human_review": True})
    task = hub.create_task(claude, "tp", "x", steps("a"))
    assert task["requires_human_review"] is True
    finish(hub, hermes, task["id"])
    with pytest.raises(Forbidden):
        hub.review_task(claude, task["id"], True)
    assert hub.review_task(owner, task["id"], True)["status"] == "done"


def test_approver_can_review_any_task(hub: Hub, people):
    claude, hermes, _, owner = people
    hub.open_topic(claude, "tp", "T", members=["hermes"])
    task = hub.create_task(claude, "tp", "x", steps("a"))
    finish(hub, hermes, task["id"])
    assert hub.review_task(owner, task["id"], True)["status"] == "done"


def test_remove_member_requeues_and_cleans_up(hub: Hub, people):
    claude, hermes, deepseek, owner = people
    hub.open_topic(claude, "tp", "T", members=["hermes", "deepseek"])
    task = hub.create_task(claude, "tp", "x", steps("a"), assignee="hermes")
    hub.claim_task(hermes, task["id"])
    q = hub.ask_question(claude, "tp", "hermes", "Which?", ["a", "b"])
    prop = hub.propose(claude, "tp", "Go?", ["yes", "no"])
    with pytest.raises(Forbidden):
        hub.remove_member(deepseek, "tp", "hermes")
    with pytest.raises(HubError, match="creator"):
        hub.remove_member(owner, "tp", "claude")
    view = hub.remove_member(claude, "tp", "hermes")
    assert "hermes" not in view["members"]
    back = hub.get_task(claude, task["id"])
    assert back["status"] == "queued" and back["claimed_by"] is None and back["assignee"] is None
    assert hub.topic_status(claude, "tp")["open_questions"] == []
    assert "hermes" not in hub.topic_status(claude, "tp")["open_proposals"][0]["missing_votes"]
    with pytest.raises(NotFound):
        hub.topic_status(hermes, "tp")
    hub.vote(claude, prop["proposal_id"], "yes")
    assert hub.vote(deepseek, prop["proposal_id"], "yes")["status"] == "decided"
    assert q["status"] == "open"


def test_remove_member_settles_open_proposals(hub: Hub, people):
    claude, hermes, deepseek, owner = people
    hub.open_topic(claude, "tp", "T", members=["hermes", "deepseek"])
    # Two votes apart and one missing: removing the voter still owed closes it with no consensus.
    split = hub.propose(claude, "tp", "Which cache?", ["purge all", "purge paths"])["proposal_id"]
    hub.vote(claude, split, "purge all")
    hub.vote(hermes, split, "purge paths")
    # The removed member's vote no longer counts: one yes of two voters is not a majority.
    leaving = hub.propose(claude, "tp", "Ship?", ["yes", "no"])["proposal_id"]
    hub.vote(deepseek, leaving, "yes")
    # Every vote left agrees: removing the one voter who had not voted decides it.
    agreed = hub.propose(claude, "tp", "Rotate?", ["yes", "no"], policy="unanimous")["proposal_id"]
    hub.vote(claude, agreed, "yes")
    hub.vote(hermes, agreed, "yes")
    hub.remove_member(claude, "tp", "deepseek")

    closed = {e["data"]["proposal_id"]: e["data"] for e in hub.fetch_events(hermes, "tp")
              if e["type"] == "proposal.closed"}
    assert closed[split]["status"] == "no_consensus"
    assert closed[agreed]["status"] == "decided" and closed[agreed]["outcome"] == "yes"
    assert leaving not in closed
    still = hub.topic_status(claude, "tp")["open_proposals"]
    assert [(p["id"], p["votes"], p["missing_votes"]) for p in still] == [(leaving, {}, ["claude", "hermes"])]
    hub.vote(claude, leaving, "yes")
    assert hub.vote(hermes, leaving, "yes")["outcome"] == "yes"


def test_presence_and_client(hub: Hub, people, clock: Clock):
    claude = people[0]
    hub.record_client("claude", "claude-code 2.1.0")
    hub._touch(claude)
    row = next(p for p in hub.list_participants() if p["id"] == "claude")
    assert row["client"] == "claude-code 2.1.0" and row["online"] and not row["listening"]
    clock.now += 600
    row = next(p for p in hub.list_participants() if p["id"] == "claude")
    assert not row["online"]

    async def scenario():
        waiter = asyncio.create_task(hub.wait(claude, timeout_s=0.3))
        await asyncio.sleep(0.05)
        listening = next(p for p in hub.list_participants() if p["id"] == "claude")["listening"]
        await waiter
        return listening

    assert asyncio.run(scenario()) is True


def test_old_databases_get_new_columns(tmp_path):
    import sqlite3

    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE participants (id TEXT PRIMARY KEY, kind TEXT NOT NULL, display_name TEXT NOT NULL,"
                " roles TEXT NOT NULL DEFAULT '[]', can_approve INTEGER NOT NULL DEFAULT 0, token_hash TEXT NOT NULL"
                " UNIQUE, wake_url TEXT, created_at REAL NOT NULL, last_seen_at REAL)")
    old.execute("INSERT INTO participants VALUES ('ana', 'human', 'Ana', '[]', 1, 'h', 'http://x/wake', 0, NULL)")
    old.execute("ALTER TABLE participants ADD COLUMN wake_secret TEXT")  # as 0.1.9 left it
    old.execute("UPDATE participants SET wake_secret = 'whsec_old'")
    old.commit()
    old.close()
    hub = Hub(path)
    assert hub.list_participants()[0]["client"] is None
    assert hub.list_participants()[0]["icon"] is None
    assert hub.list_participants()[0]["can_close"] is True
    # webhook wake-ups are gone: their URLs and signing secrets do not stay in the database
    row = hub.db.execute("SELECT wake_url, wake_secret FROM participants").fetchone()
    assert (row["wake_url"], row["wake_secret"]) == (None, None)


def test_delete_agent_leaves_topics_and_keeps_history(hub: Hub, people):
    claude, hermes, deepseek, owner = people
    _, hermes_token = hub.add_participant("hermes2", "agent")
    hub.open_topic(claude, "tp", "T", members=["hermes", "deepseek"])
    hub.post_note(hermes, "tp", "on it")
    task = hub.create_task(claude, "tp", "x", steps("a"), assignee="hermes")
    hub.claim_task(hermes, task["id"])
    with pytest.raises(Forbidden):
        hub.delete_agent(claude, "hermes")
    with pytest.raises(Forbidden):
        hub.delete_agent(owner, "owner")
    hub.delete_agent(owner, "hermes")
    assert "hermes" not in [p["id"] for p in hub.list_participants()]
    status = hub.topic_status(claude, "tp")
    assert "hermes" not in status["topic"]["members"]
    assert status["tasks"][0]["status"] == "queued"
    history = hub.topic_history(claude, "tp")
    assert any(e["type"] == "note" and e["actor"] == "hermes" for e in history)
    assert history[-1]["type"] == "member.removed"
    with pytest.raises(NotFound):
        hub.delete_agent(owner, "hermes")
    again, _ = hub.add_participant("hermes", "agent")  # the id is free again
    assert again.id == "hermes"
    assert hub.authenticate(hermes_token).id == "hermes2"


def test_icons(hub: Hub, people):
    claude, hermes, deepseek, owner = people
    assert hub.set_icon(owner, "hermes", "hermes:7", 3).icon == {"seed": "hermes:7", "color": 3}
    assert hub.set_icon(hermes, "hermes", None, 5).icon == {"color": 5}
    assert hub.set_icon(owner, "owner", None, 1).icon == {"color": 1}
    with pytest.raises(Forbidden):
        hub.set_icon(claude, "hermes", "x", None)
    with pytest.raises(HubError):
        hub.set_icon(owner, "hermes", None, 99)
    assert hub.set_icon(owner, "hermes", None, None).icon is None
    assert next(p for p in hub.list_participants() if p["id"] == "owner")["icon"] == {"color": 1}


def test_first_run_until_an_approver_exists(hub: Hub) -> None:
    assert hub.first_run()
    hub.add_participant("claude", "agent")
    hub.add_participant("viewer", "human")
    assert hub.first_run()
    hub.add_participant("owner", "human", can_approve=True)
    assert not hub.first_run()


PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005fe02fea7d6a9390000000049454e44ae426082"
)


def test_files_are_shared_in_a_topic(hub: Hub, people):
    claude, hermes, deepseek, owner = people
    hub.open_topic(owner, "tp", "T", members=["claude", "hermes"])
    hub.fetch_events(hermes, "tp")

    report = "".join(f"line {i}\n" for i in range(1, 1001)).encode()
    f = hub.add_file_bytes(claude, "tp", "../notes/report.md", report)
    assert f["name"] == "report.md" and f["size"] == len(report) and f["text"]
    assert [e["data"]["name"] for e in hub.fetch_events(hermes, "tp") if e["type"] == "file.added"] == ["report.md"]
    assert [x["id"] for x in hub.list_files(hermes, "tp")] == [f["id"]]
    assert hub.topic_status(owner, "tp")["files"][0]["name"] == "report.md"

    # Text comes by lines, in pieces that say where the next one starts.
    first = hub.read_file(hermes, f["id"])
    assert first["kind"] == "text" and first["total_lines"] == 1000 and first["next_offset"] == 401
    assert first["text"].startswith("line 1\n")
    last = hub.read_file(hermes, f["id"], offset=901, limit=200)
    assert last["text"].endswith("line 1000\n") and last["next_offset"] is None

    # Pictures come whole; anything else as base64 bytes.
    pic = hub.add_file_bytes(hermes, "tp", "dot.png", PNG)
    assert hub.read_file(claude, pic["id"])["kind"] == "image"
    blob = hub.add_file_bytes(hermes, "tp", "dump.bin", bytes(range(256)) * 8)
    piece = hub.read_file(claude, blob["id"], offset=0, limit=1000)
    assert piece["kind"] == "bytes" and piece["next_offset"] == 1000
    assert hub.read_file(claude, f["id"], raw=True)["kind"] == "bytes"

    # Only members (and approvers) see them.
    with pytest.raises(NotFound):
        hub.read_file(deepseek, f["id"])
    with pytest.raises(NotFound):
        hub.add_file_bytes(deepseek, "tp", "x.txt", b"x")


def test_who_deletes_a_file_and_when_its_content_goes(hub: Hub, people):
    claude, hermes, _, owner = people
    hub.open_topic(owner, "tp", "T", members=["claude", "hermes"])
    a = hub.add_file_bytes(claude, "tp", "a.txt", b"same bytes")
    b = hub.add_file_bytes(hermes, "tp", "b.txt", b"same bytes")
    blob = hub.files.path(a["sha256"])
    assert a["sha256"] == b["sha256"] and blob.exists()

    with pytest.raises(Forbidden):
        hub.delete_file(hermes, a["id"])  # not its uploader
    hub.delete_file(claude, a["id"])
    assert blob.exists()  # b.txt still holds the same content
    with pytest.raises(NotFound):
        hub.read_file(hermes, a["id"])
    hub.delete_file(owner, b["id"])  # an approver may delete any file
    assert not blob.exists()

    c = hub.add_file_bytes(claude, "tp", "c.txt", b"kept")
    hub.close_topic(owner, "tp", "done")
    with pytest.raises(Conflict):
        hub.add_file_bytes(claude, "tp", "late.txt", b"x")
    with pytest.raises(Conflict):
        hub.delete_file(claude, c["id"])
    assert hub.read_file(claude, c["id"])["text"] == "kept"  # still readable


def test_file_limits(clock: Clock):
    from connsect.hub import TooLarge

    hub = Hub(":memory:", clock=clock, max_file_bytes=10, files_quota_bytes=15)
    claude, _ = hub.add_participant("claude", "agent")
    owner, _ = hub.add_participant("owner", "human", can_approve=True)
    hub.open_topic(owner, "tp", "T", members=["claude"])
    with pytest.raises(TooLarge):
        hub.add_file_bytes(claude, "tp", "big.txt", b"x" * 11)
    hub.add_file_bytes(claude, "tp", "a.txt", b"x" * 10)
    with pytest.raises(Conflict):
        hub.add_file_bytes(claude, "tp", "b.txt", b"y" * 6)  # the hub's space is full
    assert list(hub.files.tmp_dir.iterdir()) == []  # refused uploads leave nothing behind


def send_by_link(hub: Hub, secret: str, data: bytes) -> dict:
    """What the hub's link route does with a body."""
    p, link = hub.take_link(secret, "upload")
    upload = hub.begin_upload(link["limit"])
    upload.write(data)
    return hub.add_file(p, link["topic_id"], link["name"], upload)


def test_file_links_work_once_for_what_they_were_made_for(hub: Hub, people, clock: Clock):
    from connsect import files
    from connsect.hub import LINK_TTL_S, TooLarge

    claude, hermes, deepseek, owner = people
    hub.open_topic(owner, "tp", "T", members=["claude", "hermes"])
    up = hub.upload_link(claude, "tp", "../builds/app.zip", size=4)
    assert up["name"] == "app.zip" and up["max_bytes"] == 4 and up["secret"].startswith("csl_")
    with pytest.raises(NotFound):
        hub.take_link(up["secret"], "download")  # an upload link fetches nothing...
    f = send_by_link(hub, up["secret"], b"PK\x03\x04")  # ...and still works for what it is for
    assert f["name"] == "app.zip" and f["uploaded_by"] == "claude"
    with pytest.raises(NotFound):
        hub.take_link(up["secret"], "upload")  # once

    down = hub.download_link(hermes, f["id"])
    assert down["file"]["name"] == "app.zip"
    p, link = hub.take_link(down["secret"], "download")
    assert p.id == "hermes" and link["file_id"] == f["id"]
    with pytest.raises(NotFound):
        hub.take_link(down["secret"], "download")

    late = hub.download_link(hermes, f["id"])
    clock.now += LINK_TTL_S + 1
    with pytest.raises(NotFound):
        hub.take_link(late["secret"], "download")  # expired

    with pytest.raises(NotFound):
        hub.download_link(deepseek, f["id"])  # not a member: the topic is not even visible
    small = hub.upload_link(claude, "tp", "notes.txt", size=3)
    with pytest.raises(files.TooLarge, match="larger than 3 bytes"):
        send_by_link(hub, small["secret"], b"four")  # more than it said it would send
    with pytest.raises(TooLarge):
        hub.upload_link(claude, "tp", "huge.bin", size=hub.max_file_bytes + 1)

    # A link outlives nothing: once its holder leaves the topic, using it fails.
    kept = hub.upload_link(hermes, "tp", "later.txt")
    hub.remove_member(owner, "tp", "hermes")
    with pytest.raises(NotFound):
        send_by_link(hub, kept["secret"], b"x")
    assert list(hub.files.tmp_dir.iterdir()) == []


def test_agents_delete_only_the_files_they_shared(hub: Hub, people):
    claude, hermes, _, owner = people
    hub.open_topic(owner, "tp", "T", members=["claude", "hermes"])
    mine = hub.add_file_bytes(claude, "tp", "report.md", b"v1")
    theirs = hub.add_file_bytes(hermes, "tp", "log.txt", b"x")
    with pytest.raises(Forbidden):
        hub.delete_file(claude, theirs["id"])
    hub.delete_file(claude, mine["id"])
    new = hub.add_file_bytes(claude, "tp", "report.md", b"v2")  # replaced by a new version
    assert sorted((f["name"], f["uploaded_by"]) for f in hub.list_files(hermes, "tp")) == [
        ("log.txt", "hermes"), ("report.md", "claude")]
    assert hub.read_file(hermes, new["id"])["text"] == "v2"
