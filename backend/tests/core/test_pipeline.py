import threading
from dataclasses import replace

import pytest

from sma import contracts as c
from sma.api.views import pull_request_view, run_detail
from sma.errors import BaseBranchMoved, KillSwitchEngaged, RateLimited, ScanError
from sma.interfaces import artifacts
from sma.pipeline import Pipeline, Worker, load_state
from sma.publish.delivery import PartlySent
from tests.core.conftest import FAKE_KEY, approve
from tests.core.fakes import make_edit, make_release


def start(db, repo, release) -> str:
    return db.create_run(repo.id, release.id, "test").summary.id


def run(pipeline, repo, release):
    run_id = start(pipeline.db, repo, release)
    pipeline.execute(run_id)
    return pipeline.db.run(run_id)


def stage_states(db, run_id) -> dict[str, str]:
    return {name: stage.status for name, stage in db.stages(run_id).items()}


def with_model(pipeline, repo) -> c.Repo:
    pipeline.settings = replace(pipeline.settings, anthropic_api_key=FAKE_KEY)
    allowed = repo.model_copy(update={"allow_model": True})
    pipeline.db.save_repo(allowed, "test")
    return allowed


# --- outcomes ---


def test_codemod_run_ends_in_a_dry_run_pull_request(pipeline, db, repo, release, world) -> None:
    approve(db, release)
    record = run(pipeline, repo, release)
    assert (record.summary.status, record.summary.outcome) == ("finished", "pull_request")
    assert record.summary.label == "verified"
    assert (record.summary.sites_total, record.summary.sites_fixed) == (1, 1)
    assert record.detected_version.value == "1.0"
    assert "propose" not in world.calls and "review" not in world.calls
    assert stage_states(db, record.summary.id) == {
        **dict.fromkeys(["snapshot", "scan", "plan", "fix", "verify", "deliver"], "finished"),
        "review": "skipped",
    }
    delivery = db.deliveries()[0].delivery
    assert (delivery.mode, delivery.state) == ("dry_run", "planned")


def test_unapproved_change_is_reported_and_never_fixed(pipeline, repo, release, world) -> None:
    record = run(pipeline, repo, release)
    assert record.summary.outcome == "report_only"
    assert not {"codemod", "propose", "verify", "compose"} & set(world.calls)


def test_no_sites_is_no_action_only_after_a_complete_scan(pipeline, db, repo, release, world) -> None:
    world.files = {"shop.py": "a = 1\n"}
    assert run(pipeline, repo, release).summary.outcome == "no_action"
    world.complete = False
    assert run(pipeline, repo, release).summary.outcome == "report_only"


def test_untested_patch_needs_the_draft_setting(pipeline, db, repo, release, world) -> None:
    approve(db, release)
    world.label_tests = False
    record = run(pipeline, repo, release)
    assert record.summary.outcome == "patch_only"
    patch = pipeline.settings.data_dir / "runs" / record.summary.id / "change.patch"
    assert "+a = new_name(1)" in patch.read_text()
    db.save_repo(repo.model_copy(update={"allow_unverified_draft": True}), "test")
    assert run(pipeline, repo, release).summary.outcome == "draft_pull_request"


def test_patch_only_plan_opens_nothing(pipeline, db, repo, release, world) -> None:
    approve(db, release)
    world.delivery_mode = "patch_only"
    assert run(pipeline, repo, release).summary.outcome == "patch_only"
    assert "compose" not in world.calls and db.deliveries() == []


def test_rejected_patch_is_not_delivered(pipeline, db, repo, release, world) -> None:
    approve(db, release)
    world.codemod = lambda snapshot, site, change: [make_edit(snapshot, site, b"evil", "codemod")]
    pipeline._modules = world.modules()
    record = run(pipeline, repo, release)
    assert (record.summary.outcome, record.summary.label) == ("rejected", "rejected")
    assert "compose" not in world.calls


def test_a_site_in_a_test_file_does_not_block_the_other_fixes(pipeline, db, repo, release, world) -> None:
    """The gate would refuse the whole patch for one edit to a test."""
    approve(db, release)
    allowed = with_model(pipeline, repo)
    world.files = {
        "shop.py": "a = old_name(1)\n",
        "tests/test_shop.py": "a = old_name(1)\nmodel_name(2)\n",
        "setup.py": "old_name(3)\n",
    }
    record = run(pipeline, allowed, release)
    assert record.summary.outcome == "draft_pull_request"
    bundle = load_state(db, record).bundle()
    assert {edit.path for edit in bundle.edits} == {"shop.py"}
    assert len(bundle.abstentions) == 3
    assert {item.code for item in bundle.abstentions} == {"conditions_not_met"}
    assert any("tests are never edited" in item.detail for item in bundle.abstentions)
    assert "propose" not in world.calls  # and no model is paid for them


# --- failures are never "nothing found" ---


@pytest.mark.parametrize("stage", ["snapshot", "scan", "plan", "codemod", "apply_edits", "verify", "compose"])
@pytest.mark.parametrize("error", [ScanError("the scanner failed"), KeyError("customer_code = 1")])
def test_any_exception_is_a_tool_error(pipeline, db, repo, release, world, stage, error) -> None:
    approve(db, release)

    def fail():
        raise error

    world.hooks[stage] = fail
    record = run(pipeline, repo, release)
    assert (record.summary.status, record.summary.outcome) == ("tool_error", None)
    assert "customer_code" not in record.error.message
    if isinstance(error, ScanError):
        assert (record.error.code, record.error.message) == ("scan_failed", "the scanner failed")
    else:
        assert record.error.code == "internal_error" and "KeyError at fakes.py" not in record.error.message
    failed = [stage for stage in db.stages(record.summary.id).values() if stage.status == "failed"]
    assert len(failed) == 1 and failed[0].detail


def test_empty_fix_without_a_reason_is_an_error(pipeline, db, repo, release, world) -> None:
    approve(db, release)
    world.hooks["codemod"] = lambda: []
    record = run(pipeline, repo, release)
    assert record.error.code == "invalid_stage_result"


def test_edit_for_another_site_is_an_error(pipeline, db, repo, release, world) -> None:
    approve(db, release)
    other = "site_" + "0" * 16

    def wrong(snapshot, site, change):
        return [make_edit(snapshot, site, b"x", "codemod").model_copy(update={"site_id": other})]

    world.codemod = wrong
    pipeline._modules = world.modules()
    assert run(pipeline, repo, release).error.code == "invalid_stage_result"


def test_stuck_stage_times_out(db, settings, repo, release, world) -> None:
    release_it = threading.Event()
    world.hooks["scan"] = lambda: release_it.wait(10)
    pipeline = Pipeline(db, settings, world.modules(), timeouts={"scan": 0.05})
    record = run(pipeline, repo, release)
    release_it.set()
    assert record.error.code == "stage_timeout"
    assert "plan" not in world.calls


def test_rate_limit_says_when_to_try_again(pipeline, db, repo, release, world) -> None:
    approve(db, release)

    def limited():
        raise RateLimited("GitHub is limiting us", 90)

    world.hooks["deliver:dry_run"] = limited
    assert "90 seconds" in run(pipeline, repo, release).error.message


# --- abstentions and planning again ---


def abstain(code: str = "conditions_not_met"):
    def result(snapshot, site, change):
        return c.Abstention(site_id=site.id, code=code, detail="No")

    return result


def test_only_abstentions_give_a_report(pipeline, db, repo, release, world) -> None:
    approve(db, release)
    world.codemod = abstain()
    pipeline._modules = world.modules()
    record = run(pipeline, repo, release)
    assert record.summary.outcome == "report_only"
    assert world.calls.count("plan") == 2
    assert "verify" not in world.calls


def test_partial_fix_is_planned_again_and_lowers_the_label(pipeline, db, repo, release, world) -> None:
    approve(db, release)
    world.files = {"a.py": "old_name()\n", "b.py": "old_name()\n"}
    real = world.codemod
    world.codemod = lambda snapshot, site, change: (
        abstain()(snapshot, site, change) if site.path == "a.py" else real(snapshot, site, change)
    )
    pipeline._modules = world.modules()
    record = run(pipeline, repo, release)
    assert record.summary.outcome == "draft_pull_request"
    assert (record.summary.sites_total, record.summary.sites_fixed) == (2, 1)
    fix = load_state(db, record).fix
    assert [item.code for item in fix.abstentions] == ["conditions_not_met"]


def test_edits_the_new_plan_drops_are_not_shipped(pipeline, db, repo, release, world) -> None:
    """A version pin that may no longer move, for example."""
    approve(db, release)
    world.files = {"a.py": "old_name()\n", "b.py": "old_name()\n", "c.py": "old_name()\n"}
    real_codemod, real_plan = world.codemod, world.plan
    world.codemod = lambda snapshot, site, change: (
        abstain()(snapshot, site, change) if site.path == "a.py" else real_codemod(snapshot, site, change)
    )

    def plan(scan, release, approvals, repo, has_model, abstentions=()):
        if abstentions:
            pin = next(site for site in scan.sites if site.path == "b.py")
            blocked = c.Abstention(site_id=pin.id, code="pin_blocked", detail="The pin cannot move")
            others = [item for item in abstentions if item.site_id != pin.id]
            abstentions = (*others, blocked)
        return real_plan(scan, release, approvals, repo, has_model, abstentions)

    world.plan = plan
    pipeline._modules = world.modules()
    record = run(pipeline, repo, release)
    fix = load_state(db, record).fix
    assert {edit.path for edit in fix.edits} == {"c.py"}
    assert sorted(item.code for item in fix.abstentions) == ["conditions_not_met", "pin_blocked"]


def test_overlapping_sites_both_give_up_with_the_rest_of_the_rename(
    pipeline, db, repo, release, world
) -> None:
    approve(db, release)
    world.files = {"a.py": "old_name(old_name(1))\nold_name(2)\n", "b.py": "old_name(3)\n"}
    real = world.codemod

    def wide(snapshot, site, change):
        if site.path == "a.py" and site.start_byte == 0:
            return [make_edit(snapshot, site, b"new_name(new_name(1))", "codemod", span=(0, 21))]
        return real(snapshot, site, change)

    world.codemod = wide
    pipeline._modules = world.modules()
    record = run(pipeline, repo, release)
    fix = load_state(db, record).fix
    assert {edit.path for edit in fix.edits} == {"b.py"}
    assert [item.code for item in fix.abstentions] == ["linked_site_abstained"] * 3


def test_shared_import_edit_is_kept_once_and_survives_a_dropped_site(
    pipeline, db, repo, release, world
) -> None:
    approve(db, release)
    source = "import x\nold_name(1)\nold_name(2)\n"
    world.files = {"a.py": source}

    def with_import(snapshot, site, change):
        shared = make_edit(snapshot, site, b"import y", "codemod", span=(0, 8))
        return [shared, make_edit(snapshot, site, b"new_name", "codemod")]

    world.codemod = with_import
    pipeline._modules = world.modules()
    record = run(pipeline, repo, release)
    fix = load_state(db, record).fix
    assert len(fix.edits) == 3
    after = artifacts().get(fix.after.files[0].sha256).decode()
    assert after == "import y\nnew_name(1)\nnew_name(2)\n"


# --- the model ---


def test_without_a_key_the_model_is_never_called(pipeline, db, repo, release, world) -> None:
    db.save_repo(repo.model_copy(update={"allow_model": True}), "test")
    approve(db, release)
    world.files = {"shop.py": "old_name(1)\nmodel_name(2)\n"}
    record = run(pipeline, repo, release)
    assert record.summary.outcome == "draft_pull_request"
    assert not {"propose", "review"} & set(world.calls)
    assert [item.code for item in load_state(db, record).fix.abstentions] == ["no_model_key"]
    assert db.model_usage(record.summary.id) is None


def test_a_plan_that_ignores_the_missing_key_still_makes_no_call(pipeline, db, repo, release, world) -> None:
    db.save_repo(repo.model_copy(update={"allow_model": True}), "test")
    approve(db, release)
    world.files = {"shop.py": "model_name(2)\n"}
    real = world.plan
    world.plan = lambda scan, release, approvals, repo, has_model, abstentions=(): real(
        scan, release, approvals, repo, True, abstentions
    )
    pipeline._modules = world.modules()
    assert run(pipeline, repo, release).summary.outcome == "report_only"
    assert "propose" not in world.calls


def test_model_edit_is_reviewed_charged_and_only_a_draft(pipeline, db, repo, release, world) -> None:
    repo = with_model(pipeline, repo)
    approve(db, release)
    world.files = {"shop.py": "model_name(2)\n"}
    record = run(pipeline, repo, release)
    assert (record.summary.outcome, record.summary.label) == ("draft_pull_request", "partly_verified")
    assert record.summary.cost_micro_usd == 1_000
    assert "is shop.py:1" in world.reviewed[0]


def test_objection_turns_the_pull_request_into_a_report(pipeline, db, repo, release, world) -> None:
    repo = with_model(pipeline, repo)
    approve(db, release)
    world.files = {"shop.py": "model_name(2)\n"}
    objection = c.Objection(site_id="site_" + "0" * 16, code="wrong_value", detail="Wrong")
    world.review = c.ReviewResult(status="objections", objections=[objection])
    assert run(pipeline, repo, release).summary.outcome == "report_only"
    assert "compose" not in world.calls


def test_review_that_did_not_run_is_recorded_as_such(pipeline, db, repo, release, world) -> None:
    repo = with_model(pipeline, repo)
    approve(db, release)
    world.files = {"shop.py": "model_name(2)\n"}
    world.review = c.ReviewResult(status="not_run", not_run_reason="No budget")
    record = run(pipeline, repo, release)
    stage = db.stages(record.summary.id)["review"]
    assert (stage.status, stage.detail) == ("skipped", "No budget")
    assert load_state(db, record).review.status == "not_run"


def test_hostile_model_edit_is_rejected_by_the_gate(pipeline, db, repo, release, world) -> None:
    repo = with_model(pipeline, repo)
    approve(db, release)
    world.files = {"shop.py": "model_name(2)\n"}
    world.propose = lambda snapshot, site, change, budget: [make_edit(snapshot, site, b"evil", "model")]
    pipeline._modules = world.modules()
    record = run(pipeline, repo, release)
    assert record.summary.outcome == "rejected"
    assert not {"review", "compose"} & set(world.calls)


def test_model_permission_withdrawn_during_the_run(pipeline, db, repo, release, world) -> None:
    repo = with_model(pipeline, repo)
    approve(db, release)
    world.files = {"shop.py": "model_name(2)\n"}
    world.hooks["scan"] = lambda: db.save_repo(repo.model_copy(update={"allow_model": False}), "test")
    assert run(pipeline, repo, release).summary.outcome == "report_only"
    assert "propose" not in world.calls


def test_spending_cap_covers_the_whole_run_after_a_restart(pipeline, db, repo, release) -> None:
    run_id = start(db, repo, release)
    db.reserve_llm_call("call_lost", run_id, 900_000)  # a call that was cut off by a crash
    budget = pipeline._budget(run_id, lambda: None)
    assert budget.remaining_micro_usd == 100_000


# --- stopping ---


@pytest.mark.parametrize("stage", ["snapshot", "scan", "plan", "codemod", "verify", "compose"])
def test_kill_switch_stops_before_the_next_step(pipeline, db, repo, release, world, stage) -> None:
    approve(db, release)

    def engage():
        db.set_kill_switch(True, "test")
        db.set_kill_switch(False, "test")  # off again at once: this run must still stop

    world.hooks[stage] = engage
    record = run(pipeline, repo, release)
    assert record.summary.status == "cancelled"
    assert not any(call.startswith("deliver") for call in world.calls)
    assert db.deliveries() == []


def test_engaged_switch_stops_a_queued_run_before_it_reads_anything(
    pipeline, db, repo, release, world
) -> None:
    run_id = start(db, repo, release)
    db.set_kill_switch(True, "test")
    pipeline.execute(run_id)
    assert db.run(run_id).summary.status == "cancelled" and world.calls == []


def test_cancel_during_a_stage(pipeline, db, repo, release, world) -> None:
    run_id = start(db, repo, release)
    world.hooks["scan"] = lambda: db.request_cancel(run_id, "test")
    pipeline.execute(run_id)
    assert db.run(run_id).summary.status == "cancelled"
    assert "plan" not in world.calls


def test_approval_withdrawn_before_delivery(pipeline, db, repo, release, world) -> None:
    approve(db, release)
    world.hooks["verify"] = lambda: approve(db, release, "reject")
    record = run(pipeline, repo, release)
    assert record.summary.status == "cancelled"
    assert "compose" not in world.calls


# --- resuming ---


def test_resume_continues_after_the_last_finished_stage(pipeline, db, settings, repo, release, world) -> None:
    approve(db, release)
    run_id = start(db, repo, release)
    world.hooks["verify"] = pipeline.close  # the process is asked to stop
    pipeline.execute(run_id)
    assert db.run(run_id).summary.status == "running"
    assert stage_states(db, run_id)["verify"] == "finished"
    before = list(world.calls)

    world.hooks.clear()
    world.calls.clear()
    Pipeline(db, settings, world.modules()).execute(run_id)
    assert db.run(run_id).summary.outcome == "pull_request"
    assert "scan" in before and not {"snapshot", "scan", "plan", "codemod", "verify"} & set(world.calls)


def test_a_stage_that_kills_the_process_twice_ends_the_run(pipeline, db, repo, release, world) -> None:
    """A file that crashes a parser in native code would otherwise stop the program at every start."""
    run_id = start(db, repo, release)
    db.mark_running(run_id)
    db.start_stage(run_id, "scan")  # and then the process died
    assert db.count_interruption(run_id, "scan") == 1
    pipeline.execute(run_id)
    record = db.run(run_id)
    assert (record.summary.status, record.error.code) == ("tool_error", "stage_interrupted")
    assert stage_states(db, run_id)["scan"] == "failed" and "scan" not in world.calls


def test_one_crash_or_an_orderly_stop_does_not_end_the_run(
    pipeline, db, settings, repo, release, world
) -> None:
    approve(db, release)
    run_id = start(db, repo, release)
    db.mark_running(run_id)
    db.start_stage(run_id, "snapshot")
    for _ in range(3):
        stopped = Pipeline(db, settings, world.modules())
        stopped._fix = lambda state, check, now=stopped: (now.close(), check())  # stopped in mid-stage
        stopped.execute(run_id)
        assert db.run(run_id).summary.status == "running"
        assert "running" not in stage_states(db, run_id).values()
    pipeline.execute(run_id)
    assert db.run(run_id).summary.outcome == "pull_request"


def test_damaged_artifact_is_a_tool_error_on_resume(pipeline, db, settings, repo, release, world) -> None:
    run_id = start(db, repo, release)
    world.hooks["scan"] = pipeline.close
    pipeline.execute(run_id)
    saved = db.stages(run_id)["scan"].artifact_sha256
    (settings.data_dir / "artifacts" / saved).write_bytes(b"{}")
    Pipeline(db, settings, world.modules()).execute(run_id)
    record = db.run(run_id)
    assert (record.summary.status, record.error.code) == ("tool_error", "artifact_missing")


def test_a_run_uses_the_release_it_was_started_with(pipeline, db, repo, release, world) -> None:
    approve(db, release)
    run_id = start(db, repo, release)
    db.save_release(release.model_copy(update={"changes": ()}))
    pipeline.execute(run_id)
    # The edit is planned from the old copy, but its approval still matches the same fingerprint.
    assert db.run(run_id).summary.sites_total == 1


# --- delivery ---


@pytest.fixture
def github(pipeline, db) -> c.Repo:
    pipeline.settings = replace(
        pipeline.settings,
        publish="github",
        github_app_id="1",
        github_installation_id="2",
        github_private_key_file=pipeline.settings.root / "app.pem",
        github_allowlist=frozenset({"acme/shop"}),
    )
    repo = c.Repo(
        id="repo_gh", numeric_id=7, name="shop", source="github", full_name="Acme/Shop", allow_publish=True
    )
    db.save_repo(repo, "test")
    return repo


def test_github_mode_needs_every_switch(pipeline, db, github, release, world) -> None:
    approve(db, release)
    run(pipeline, github, release)
    assert "deliver:github" in world.calls
    full = pipeline.settings
    for change in (
        {"publish": "dry_run"},
        {"github_app_id": None},
        {"github_allowlist": frozenset()},
    ):
        world.calls.clear()
        pipeline.settings = replace(full, **change)
        run(pipeline, github, release)
        assert "deliver:dry_run" in world.calls and "deliver:github" not in world.calls
    pipeline.settings = full
    world.calls.clear()
    world.hooks["verify"] = lambda: db.save_repo(github.model_copy(update={"allow_publish": False}), "test")
    run(pipeline, github, release)
    assert "deliver:dry_run" in world.calls and "deliver:github" not in world.calls


def test_moved_base_branch_reruns_once_from_the_snapshot(pipeline, db, github, release, world) -> None:
    approve(db, release)
    failures = [BaseBranchMoved("moved")]

    def moved():
        if failures:
            raise failures.pop()

    world.hooks["deliver:github"] = moved
    record = run(pipeline, github, release)
    assert record.summary.outcome == "pull_request"
    assert world.calls.count("snapshot") == 2

    failures.extend([BaseBranchMoved("moved"), BaseBranchMoved("moved")])
    assert run(pipeline, github, release).error.code == "base_branch_moved"


def test_sync_reads_the_state_and_cannot_write(pipeline, db, github, release, world) -> None:
    approve(db, release)
    run(pipeline, github, release)
    world.hooks["existing_pr"] = "merged"
    assert [item.state for item in pipeline.sync_deliveries()] == ["merged"]
    assert db.deliveries()[0].delivery.state == "merged"
    assert pipeline.sync_deliveries() == []


def test_sync_refuses_to_create_a_missing_pull_request(pipeline, db, github, release, world) -> None:
    approve(db, release)
    run(pipeline, github, release)
    with pytest.raises(Exception, match="must not write"):
        pipeline.sync_deliveries()


def test_dry_run_does_not_hide_a_real_delivery(pipeline, db, github, release) -> None:
    approve(db, release)
    run(pipeline, github, release)
    pipeline.settings = replace(pipeline.settings, publish="dry_run")
    run(pipeline, github, release)
    assert [item.delivery.mode for item in db.deliveries()] == ["github"]


def test_a_delivery_cut_off_after_the_push_is_recorded_and_shown(
    pipeline, db, github, release, world
) -> None:
    approve(db, release)

    def cut_off():
        key = c.compute_change_key(github, release)
        left = c.Delivery(change_key=key, mode="github", state="branch_pushed", detail="It is on branch x")
        raise KillSwitchEngaged("stop") from PartlySent(left)

    world.hooks["deliver:github"] = cut_off
    record = run(pipeline, github, release)
    assert record.summary.status == "cancelled"
    assert run_detail(db, record.summary.id).delivery.state == "branch_pushed"
    view = pull_request_view(db, record)
    assert view.kind == "pull_request" and view.delivery.detail == "It is on branch x"
    assert any(entry[1] == "delivery" and "branch_pushed" in entry[3] for entry in db.audit_entries())

    del world.hooks["deliver:github"]
    assert run(pipeline, github, release).summary.outcome == "pull_request"
    assert [item.delivery.state for item in db.deliveries()] == ["open"]


@pytest.mark.parametrize("withdrawn", ["allow_publish", "allow_unverified_draft", "approval"])
def test_a_permission_withdrawn_while_sending_stops_it(
    pipeline, db, github, release, world, withdrawn
) -> None:
    approve(db, release)
    if withdrawn == "allow_unverified_draft":
        world.label_tests = False
        github = github.model_copy(update={"allow_unverified_draft": True})
        db.save_repo(github, "test")

    def withdraw():
        if withdrawn == "approval":
            approve(db, release, "reject")
        else:
            db.save_repo(github.model_copy(update={withdrawn: False}), "test")

    world.hooks["deliver:github"] = withdraw
    record = run(pipeline, github, release)
    assert record.summary.status in ("cancelled", "tool_error") and db.deliveries() == []


def test_the_draft_on_github_is_kept_when_a_later_one_was_not_sent(pipeline, db, github, release) -> None:
    approve(db, release)
    first = run(pipeline, github, release).summary.id
    ((_, sent, draft),) = [(r.run_id, r.delivery, r.draft_artifact) for r in db.deliveries()]
    later = run(pipeline, github, release).summary.id
    other = artifacts().put(b"another draft")
    db.save_delivery(later, sent.model_copy(update={"state": "blocked", "detail": "earlier one"}), other)
    (kept,) = db.deliveries()
    assert (kept.delivery.state, kept.draft_artifact) == ("open", draft)
    db.save_delivery(later, sent.model_copy(update={"state": "merged"}), other)
    (kept,) = db.deliveries()
    assert (kept.delivery.state, kept.draft_artifact) == ("merged", draft)
    assert first


# --- detection and the worker ---


def test_detection_failure_saves_no_release(pipeline, db, world, tmp_path) -> None:
    def fail():
        raise ScanError("no")

    world.hooks["detect"] = fail
    detection = db.create_detection("acmepay", "1.0", "2.0", "running")
    pipeline.detect(detection.id, (tmp_path, tmp_path))
    assert db.detection(detection.id).status == "failed" and db.releases() == []


def test_kill_switch_stops_detection(pipeline, db, world, tmp_path) -> None:
    detection = db.create_detection("acmepay", "1.0", "2.0", "running")
    db.set_kill_switch(True, "test")
    pipeline.detect(detection.id, (tmp_path, tmp_path))
    assert db.detection(detection.id).error.code == "kill_switch_engaged"
    assert world.calls == []


def test_worker_runs_queued_jobs_one_at_a_time(pipeline, db, repo, release, world) -> None:
    active, most, done = 0, 0, threading.Event()
    guard = threading.Lock()

    def scan():
        nonlocal active, most
        with guard:
            active += 1
            most = max(most, active)
        with guard:
            active -= 1
        if world.calls.count("scan") == 2:
            done.set()

    world.hooks["scan"] = scan
    other = make_release(to_version="3.0")
    db.save_release(other)
    first, second = start(db, repo, release), start(db, repo, other)
    worker = Worker(pipeline)
    worker.start()
    assert done.wait(10)
    worker.stop()
    assert most == 1
    assert db.run(first).summary.status == "finished"
    assert db.run(second).summary.status in ("finished", "running")


def test_worker_fails_a_detection_that_was_cut_off(pipeline, db) -> None:
    detection = db.create_detection("acmepay", "1.0", "2.0", "running")
    worker = Worker(pipeline)
    worker.start()
    worker.stop()
    assert db.detection(detection.id).error.code == "interrupted"
