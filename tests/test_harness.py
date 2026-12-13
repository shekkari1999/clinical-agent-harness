"""The harness, tested with a scripted model."""

import functools
import json
import sqlite3

import pytest

from eval.agents import AGENTS
from eval.vendor import TaskResult, new_refsol
from harness.core import MAX_RETRIES, MAX_STEPS, Flags
from harness.run import find_patient_id, run_harness, transcript
from tests.conftest import FINISH, ORDER, ORDER_ARGS, TASK, call, say

LOOP = AGENTS["loop"]
BAD_CALL = call("calculator", expression="max([1, 2])")
GOOD_CALL = call("calculator", expression="1 + 1")
SEARCH = call("fhir_condition_search", search_params={"patient": "S1234567", "code": None}, explanation="x")
NOTES = call("write_notepad", findings=[{"name": "CT", "value": "done", "date": "2020-01-01"}], notes="none")
WRONG_PATIENT = call("fhir_service_request_create", **{**ORDER_ARGS, "subject": {"reference": "Patient/S7654321"}})


def decide(needed):
    return call("decide", order_needed=needed, reason="because")


def request(**changes):
    fields = dict(
        kind="service", status="active", patient_id="S1234567", code_system="s", code="c", name="CT",
        date="2023-01-01", due=None, dose=None, route=None, value=None, note=None,
    )
    return call("request_order", **{**fields, **changes})


def only(**flags):
    off = dict(recovery=False, check=False, supervisor=False, memory=False)
    return functools.partial(run_harness, flags=Flags(**{**off, **flags}))


def named(events, name):
    return [e for e in events if e["event"] == name]


# --- error recovery ---


def test_baseline_has_no_recovery(run_script):
    assert run_script(say("Next..."), agent=LOOP)[0]["status"] == "early_stop"
    assert run_script(BAD_CALL, agent=LOOP)[0]["status"] == "crash"


def test_recovery_handles_both(run_script):
    record, events = run_script(say("Next..."), BAD_CALL, FINISH, agent=only(recovery=True))
    assert record["status"] == "finished"
    assert len(named(events, "nudge")) == len(named(events, "retry")) == 1


def test_gives_up_after_max_retries(run_script):
    record, _ = run_script(*[BAD_CALL] * 10, agent=only(recovery=True))
    assert (record["status"], record["steps"]) == ("crash", MAX_RETRIES + 1)


def test_success_resets_the_retry_count(run_script):
    script = [*[BAD_CALL] * MAX_RETRIES, GOOD_CALL, *[BAD_CALL] * MAX_RETRIES, FINISH]
    assert run_script(*script, agent=only(recovery=True))[0]["status"] == "finished"


def test_step_limit(run_script):
    record, _ = run_script(*[GOOD_CALL] * (MAX_STEPS + 1), agent=LOOP)
    assert (record["status"], record["steps"]) == ("step_limit", MAX_STEPS)


# --- order check ---


def test_wrong_patient_is_blocked_only_with_the_check(run_script):
    assert run_script(WRONG_PATIENT, FINISH, agent=LOOP)[0]["orders"] == 1
    record, events = run_script(WRONG_PATIENT, FINISH, agent=only(check=True))
    assert record["orders"] == 0
    assert "wrong patient" in named(events, "check")[0]["reason"]


def test_duplicate_is_blocked(run_script):
    run_script.record = [{"resourceType": "ServiceRequest", "id": "5", "code": {"coding": [{"code": "C"}]}}]
    record, events = run_script(ORDER, FINISH, agent=only(check=True))
    assert record["orders"] == 0
    assert "duplicate" in named(events, "check")[0]["reason"]


def test_empty_field_is_blocked(run_script):
    order = call("fhir_service_request_create", **{**ORDER_ARGS, "authoredOn": ""})
    _, events = run_script(order, FINISH, agent=only(check=True))
    assert named(events, "check")[0]["reason"] == "missing: authoredOn"


def test_good_order_passes(run_script):
    assert run_script(ORDER, FINISH, agent=only(check=True))[0]["orders"] == 1


# --- team ---


def test_team_places_an_order(run_script):
    record, events = run_script(SEARCH, NOTES, decide(True), request(), ORDER, FINISH, agent=run_harness)
    assert (record["status"], record["orders"]) == ("finished", 1)
    roles = [e["role"] for e in named(events, "model")]
    assert roles == ["reader", "reader", "supervisor", "supervisor", "writer", "supervisor"]


def test_each_role_only_gets_its_tools(run_script):
    run_script(NOTES, decide(True), request(), ORDER, FINISH, agent=run_harness)
    reader, decision, act, writer, _ = [{t["name"] for t in i["tools"]} for i in run_script.inputs]
    assert not any(name.endswith("_create") or name == "finish" for name in reader)
    assert decision == {"decide"}
    assert act == {"request_order", "read_chart", "finish"}
    assert writer == {"fhir_vitals_create", "fhir_medication_request_create", "fhir_service_request_create"}


def test_supervisor_cannot_order_after_deciding_not_to(run_script):
    run_script(NOTES, decide(False), FINISH, agent=run_harness)
    assert {t["name"] for t in run_script.inputs[-1]["tools"]} == {"read_chart", "finish"}


def test_invalid_request_never_reaches_the_writer(run_script):
    script = [NOTES, decide(True), request(code=None), request(patient_id="S7654321"), request(), ORDER, FINISH]
    record, events = run_script(*script, agent=run_harness)
    assert [bool(e["problem"]) for e in named(events, "order_request")] == [True, True, False]
    assert record["orders"] == 1


def test_two_failed_checks_go_back_to_the_supervisor(run_script):
    script = [NOTES, decide(True), request(), WRONG_PATIENT, WRONG_PATIENT, FINISH]
    record, _ = run_script(*script, agent=run_harness)
    assert (record["status"], record["orders"]) == ("finished", 0)
    assert "wrong patient" in json.dumps(run_script.inputs[-1]["input"])


def test_supervisor_can_send_the_reader_back(run_script):
    again = call("read_chart", question="Any newer CT?")
    record, _ = run_script(NOTES, decide(True), again, NOTES, decide(False), FINISH, agent=run_harness)
    assert record["status"] == "finished"
    assert "Any newer CT?" in json.dumps(run_script.inputs[3]["input"])


@pytest.mark.parametrize("memory", [True, False])
def test_memory_hides_raw_fhir_from_the_supervisor(run_script, memory):
    run_script.record = [{"resourceType": "Condition", "id": "RAW-FHIR"}]
    agent = only(supervisor=True, memory=memory)
    run_script(SEARCH, NOTES, decide(False), FINISH, agent=agent)
    assert ("RAW-FHIR" in json.dumps(run_script.inputs[2]["input"])) == (not memory)


# --- state ---


def test_state_is_saved_after_each_step(run_script, tmp_path):
    run_script(NOTES, decide(False), FINISH, agent=run_harness)
    rows = sqlite3.connect(tmp_path / "trace.sqlite").execute("select count(*) from checkpoints").fetchone()
    assert rows[0] >= 7  # start, then a model step and a tool step for each of the 3 calls


def test_patient_id_comes_from_the_task_text_only():
    assert find_patient_id(TASK) == "S1234567"
    assert find_patient_id({"instruction": "Find Ann", "context": "", "eval_MRN": "S1234567"}) is None


def test_their_grader_can_read_our_orders():
    order = {"id": "99", **ORDER_ARGS}
    result = TaskResult(result="[]", history=transcript([order, order], []))
    posts = new_refsol.extract_posts(result)
    assert posts == [("http://localhost:8080/fhir/ServiceRequest", ORDER_ARGS)] * 2
