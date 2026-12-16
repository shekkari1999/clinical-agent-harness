"""The harness, tested with a scripted model."""

import functools
import json
import sqlite3
from types import SimpleNamespace

import pytest

from eval.agents import AGENTS
from eval.vendor import TaskResult, new_refsol
from harness.core import MAX_RETRIES, MAX_STEPS, Flags
from harness import search
from harness.check import check_order
from harness.handoffs import REQUEST_ORDER
from harness.run import find_patient_id, run_harness, transcript
from tests.conftest import FINISH, ORDER, ORDER_ARGS, TASK, call, say

LOOP = AGENTS["loop"]
BAD_CALL = call("calculator", expression="max([1, 2])")
GOOD_CALL = call("calculator", expression="1 + 1")
SEARCH = call("fhir_condition_search", search_params={"patient": "S1234567", "code": None}, explanation="x")


def notes(not_done_yet=()):
    ct = {"name": "CT", "value": "done", "date": "2020-01-01"}
    return call("write_notepad", findings=[ct], not_done_yet=list(not_done_yet), notes="none")


NOTES = notes()
WRONG_PATIENT = call("fhir_service_request_create", **{**ORDER_ARGS, "subject": {"reference": "Patient/S7654321"}})


def route(path):
    return call("route", path=path, reason="because")


ROUTE_CHART = route("chart")


def decide(needed):
    return call("decide", order_needed=needed, reason="because")


def request(**changes):
    fields = dict(
        kind="service", status="active", patient_id="S1234567", code_system="s", code="c", name="CT",
        date="2023-01-01", due=None, dose=None, route=None, value=None, note=None,
    )
    return call("request_order", **{**fields, **changes})


def only(**flags):
    off = dict(recovery=False, check=False, supervisor=False, search=False)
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
    run_script.record = [{"resourceType": "ServiceRequest", "id": "5", "code": {"coding": [{"code": "AB-C"}]}}]
    record, events = run_script(ORDER, FINISH, agent=only(check=True))
    assert record["orders"] == 0
    assert "duplicate" in named(events, "check")[0]["reason"]


def test_empty_field_is_blocked(run_script):
    order = call("fhir_service_request_create", **{**ORDER_ARGS, "authoredOn": ""})
    _, events = run_script(order, FINISH, agent=only(check=True))
    assert named(events, "check")[0]["reason"] == "missing: authoredOn"


def test_good_order_passes(run_script):
    assert run_script(ORDER, FINISH, agent=only(check=True))[0]["orders"] == 1


@pytest.mark.parametrize("code, allowed", [("AB-c", True), ("c", False), ("AB", False), ("ab-c", False), ("", True)])
def test_code_must_be_in_the_task_exactly(run_script, code, allowed):
    concept = {"coding": [{"system": "s", "code": code, "display": "d"}], "text": "CT"}
    reason = check_order("fhir_service_request_create", {**ORDER_ARGS, "code": concept}, "S1234567", TASK["instruction"])
    assert (reason is None) == allowed


def test_writer_can_correct_a_split_code(run_script):
    split = call("fhir_service_request_create", **{**ORDER_ARGS, "code": {"coding": [{"system": "AB", "code": "c", "display": "d"}]}})
    script = [ROUTE_CHART, NOTES, decide(True), request(), split, ORDER, FINISH]
    record, events = run_script(*script, agent=run_harness)
    assert [e["passed"] for e in named(events, "check")] == [False, True]
    assert "'c' is not in the task" in json.dumps(run_script.inputs[5]["input"])  # the writer is told why
    assert record["orders"] == 1


def medication(status):
    return call(
        "fhir_medication_request_create", resourceType="MedicationRequest", status=status, intent="order",
        medicationCodeableConcept={"coding": [], "text": "Heparin"}, authoredOn="2023-01-01",
        dosageInstruction=[{"route": "SC", "doseAndRate": [
            {"doseQuantity": {"value": 1, "unit": "u"}, "rateQuantity": {"value": 1, "unit": "u"}}]}],
        subject={"reference": "Patient/S1234567"},
    )  # fmt: skip


def test_a_stop_request_cannot_become_an_active_order(run_script):
    stop = request(kind="medication", status="stopped", code=None, name="Heparin")
    script = [ROUTE_CHART, NOTES, decide(True), stop, medication("active"), medication("stopped"), FINISH]
    record, events = run_script(*script, agent=run_harness)
    first, second = named(events, "check")
    assert "the request says 'stopped'" in first["reason"] and second["passed"]
    assert record["orders"] == 1


VITAL = {
    "resourceType": "Observation", "status": "final", "code": {"text": "BP"}, "valueString": "118/77 mmHg",
    "effectiveDateTime": "2023-01-01", "subject": {"reference": "Patient/S1234567"},
}  # fmt: skip


HEPARIN = json.loads(medication("active").output[0].arguments)


@pytest.mark.parametrize("stopped, record_id, allowed", [
    (None, "5", False),  # still active
    ("Heparin", "5", True),  # stopped in this task, so it can be replaced
    ("Warfarin", "5", False),  # a different drug was stopped
    ("Heparin", "9", False),  # the replacement itself: never place it twice
])  # fmt: skip
def test_a_stopped_order_can_be_replaced_once(run_script, stopped, record_id, allowed):
    run_script.record = [{"resourceType": "MedicationRequest", "id": record_id, "medicationCodeableConcept": {"text": "HEPARIN"}}]
    placed = [{**HEPARIN, "id": "9"}] if record_id == "9" else []
    if stopped:
        placed.append({**HEPARIN, "id": "8", "status": "stopped", "medicationCodeableConcept": {"text": stopped}})
    reason = check_order("fhir_medication_request_create", HEPARIN, "S1234567", "", placed=placed)
    assert (reason is None) == allowed


def test_status_of_a_measurement_is_not_compared():
    vital = {**VITAL, "effectiveDateTime": ""}
    reason = check_order("fhir_vitals_create", vital, "S1234567", "", asked_status="active")
    assert reason == "missing: effectiveDateTime"  # it got past the status rule


@pytest.mark.parametrize("value, allowed", [("118/77 mmHg", True), ("118/77", True), ("118", False), ("77 mmHg", False)])
def test_a_recorded_value_must_be_in_the_task_whole(monkeypatch, value, allowed):
    monkeypatch.setattr("harness.check.find_duplicate", lambda *a: None)
    vital = {**VITAL, "valueString": value}
    reason = check_order("fhir_vitals_create", vital, "S1234567", 'The BP is "118/77 mmHg".')
    assert (reason is None) == allowed


def test_the_team_can_stop_an_order_and_replace_it(run_script):
    """The whole path: the orders placed earlier in the task reach the check."""
    run_script.record = [{"resourceType": "MedicationRequest", "id": "5", "medicationCodeableConcept": {"text": "Heparin"}}]
    stop = request(kind="medication", status="stopped", code=None, name="Heparin")
    new = request(kind="medication", code=None, name="Heparin", dose="1 u", route="SC")
    script = [ROUTE_CHART, NOTES, decide(True), stop, medication("stopped"), new, medication("active"), FINISH]
    assert run_script(*script, agent=run_harness)[0]["orders"] == 2


# --- routing ---


@pytest.mark.parametrize("path", ["record", "order"])
def test_a_direct_instruction_skips_the_reader_and_decide(run_script, path):
    record, events = run_script(route(path), request(), ORDER, FINISH, agent=run_harness)
    assert (record["status"], record["orders"]) == ("finished", 1)
    assert [e["role"] for e in named(events, "model")] == ["route", "supervisor", "writer", "supervisor"]
    assert named(events, "route")[0]["path"] == path
    assert "does not need proof from the chart" in json.dumps(run_script.inputs[1]["input"])
    assert {t["name"] for t in run_script.inputs[1]["tools"]} == {"request_order", "read_chart", "finish"}


def test_a_direct_order_is_still_checked(run_script):
    record, _ = run_script(route("order"), request(), WRONG_PATIENT, WRONG_PATIENT, FINISH, agent=run_harness)
    assert (record["status"], record["orders"]) == ("finished", 0)


def test_a_direct_instruction_can_still_reach_the_reader(run_script):
    look = call("read_chart", question="Any allergy?")
    script = [route("order"), look, NOTES, decide(True), request(), ORDER, FINISH]
    record, _ = run_script(*script, agent=run_harness)
    assert (record["status"], record["orders"]) == ("finished", 1)


def test_a_bad_route_is_retried(run_script):
    record, events = run_script(route("nowhere"), ROUTE_CHART, NOTES, decide(False), FINISH, agent=run_harness)
    assert record["status"] == "finished"
    assert named(events, "retry")[0]["role"] == "route"


# --- team ---


def test_team_places_an_order(run_script):
    record, events = run_script(ROUTE_CHART, SEARCH, NOTES, decide(True), request(), ORDER, FINISH, agent=run_harness)
    assert (record["status"], record["orders"]) == ("finished", 1)
    roles = [e["role"] for e in named(events, "model")]
    assert roles == ["route", "reader", "reader", "supervisor", "supervisor", "writer", "supervisor"]


def test_each_role_only_gets_its_tools(run_script):
    run_script(ROUTE_CHART, NOTES, decide(True), request(), ORDER, FINISH, agent=run_harness)
    routing, reader, decision, act, writer, _ = [{t["name"] for t in i["tools"]} for i in run_script.inputs]
    assert routing == {"route"}
    assert not any(name.endswith("_create") or name == "finish" for name in reader)
    assert decision == {"decide"}
    assert act == {"request_order", "read_chart", "finish"}
    assert writer == {"fhir_vitals_create", "fhir_medication_request_create", "fhir_service_request_create"}


def test_a_nudge_or_retry_returns_to_the_same_step(run_script):
    bad_decide = call("decide", order_needed="maybe", reason="because")
    script = [ROUTE_CHART, NOTES, say("Hmm"), bad_decide, decide(True), say("Hmm"), request(), ORDER, FINISH]
    record, _ = run_script(*script, agent=run_harness)
    assert (record["status"], record["orders"]) == ("finished", 1)
    tools = [{t["name"] for t in i["tools"]} for i in run_script.inputs]
    assert tools[2] == tools[3] == tools[4] == {"decide"}
    assert tools[5] == tools[6] == {"request_order", "read_chart", "finish"}


def test_supervisor_cannot_order_after_deciding_not_to(run_script):
    run_script(ROUTE_CHART, NOTES, decide(False), FINISH, agent=run_harness)
    assert {t["name"] for t in run_script.inputs[-1]["tools"]} == {"read_chart", "finish"}


def test_invalid_request_never_reaches_the_writer(run_script):
    script = [ROUTE_CHART, NOTES, decide(True), request(code=None), request(patient_id="S7654321"), request(), ORDER, FINISH]
    record, events = run_script(*script, agent=run_harness)
    assert [bool(e["problem"]) for e in named(events, "order_request")] == [True, True, False]
    assert record["orders"] == 1


def test_two_failed_checks_go_back_to_the_supervisor(run_script):
    script = [ROUTE_CHART, NOTES, decide(True), request(), WRONG_PATIENT, WRONG_PATIENT, FINISH]
    record, _ = run_script(*script, agent=run_harness)
    assert (record["status"], record["orders"]) == ("finished", 0)
    assert "wrong patient" in json.dumps(run_script.inputs[-1]["input"])


def test_supervisor_can_send_the_reader_back(run_script):
    again = call("read_chart", question="Any newer CT?")
    record, _ = run_script(ROUTE_CHART, NOTES, decide(True), again, NOTES, decide(False), FINISH, agent=run_harness)
    assert record["status"] == "finished"
    assert "Any newer CT?" in json.dumps(run_script.inputs[4]["input"])


def test_the_notepad_keeps_needed_orders_apart_from_the_chart(run_script):
    again = call("read_chart", question="Anything else?")
    script = [ROUTE_CHART, notes(["order potassium"]), decide(True), again, notes(["order a lab"]), decide(False), FINISH]
    _, events = run_script(*script, agent=run_harness)
    assert "not_done_yet" in json.dumps(run_script.inputs[2]["input"])  # the supervisor sees the list
    first, second = named(events, "notepad")
    assert first["not_done_yet"] == ["order potassium"]
    assert "potassium" not in json.dumps(first["findings"])
    assert second["not_done_yet"] == ["order a lab"]  # the newer list replaces the older one
    assert len(second["findings"]) == 2  # findings add up


def test_a_drug_without_a_code_is_placed_without_one(run_script):
    heparin = request(kind="medication", code_system=None, code=None, name="Heparin", dose="1 u", route="SC")
    script = [ROUTE_CHART, NOTES, decide(True), heparin, medication("active"), FINISH]
    record, events = run_script(*script, agent=run_harness)
    assert (record["orders"], named(events, "check")[0]["passed"]) == (1, True)
    assert "Never make up a code" in run_script.inputs[4]["input"][0]["content"]  # the writer is told


def test_the_order_request_asks_for_the_full_ndc_address():
    assert "http://hl7.org/fhir/sid/ndc" in json.dumps(REQUEST_ORDER.json_schema())


def test_the_supervisor_sees_the_notepad_not_raw_fhir(run_script):
    run_script.record = [{"resourceType": "Condition", "id": "RAW-FHIR"}]
    run_script(ROUTE_CHART, SEARCH, NOTES, decide(False), FINISH, agent=run_harness)
    reader, supervisor = (json.dumps(run_script.inputs[i]["input"]) for i in (2, 3))
    assert "RAW-FHIR" in reader and "RAW-FHIR" not in supervisor


# --- approval ---


@pytest.mark.parametrize("supervisor", [True, False])
def test_nothing_is_placed_before_a_person_approves(run_script, monkeypatch, supervisor):
    posts, shown = [], []
    reply = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"resourceType": "ServiceRequest", "id": "9"})
    monkeypatch.setattr("requests.post", lambda url, **kwargs: posts.append(url) or reply)

    def approve(order):
        shown.append((order["code"]["coding"][0]["code"], len(posts)))
        return "yes"

    script = [ROUTE_CHART, NOTES, decide(True), request(), ORDER, FINISH] if supervisor else [ORDER, FINISH]
    agent = functools.partial(only(check=True, supervisor=supervisor), approve=approve)
    record, _ = run_script(*script, agent=agent)
    assert shown == [("AB-c", 0)]  # asked once, with nothing sent to the server yet
    assert (record["status"], record["orders"], len(posts)) == ("finished", 1, 1)


@pytest.mark.parametrize("supervisor", [True, False])
def test_a_rejected_order_is_not_placed(run_script, supervisor):
    script = [ROUTE_CHART, NOTES, decide(True), request(), ORDER, FINISH] if supervisor else [ORDER, FINISH]
    agent = functools.partial(only(supervisor=supervisor), approve=lambda order: "patient is allergic")
    record, _ = run_script(*script, agent=agent)
    assert (record["status"], record["orders"]) == ("finished", 0)
    assert "patient is allergic" in json.dumps(run_script.inputs[-1]["input"])  # the model is told why


def test_a_blocked_order_never_reaches_the_person(run_script):
    agent = functools.partial(only(check=True), approve=lambda order: pytest.fail("should not be asked"))
    assert run_script(WRONG_PATIENT, FINISH, agent=agent)[0]["status"] == "finished"


# --- state ---


def test_state_is_saved_after_each_step(run_script, tmp_path):
    run_script(ROUTE_CHART, NOTES, decide(False), FINISH, agent=run_harness)
    rows = sqlite3.connect(tmp_path / "trace.sqlite").execute("select count(*) from checkpoints").fetchone()
    assert rows[0] >= 9  # start, then a model step and a tool step for each of the 4 calls


def test_patient_id_comes_from_the_task_text_only():
    assert find_patient_id(TASK) == "S1234567"
    assert find_patient_id({"instruction": "Find Ann", "context": "", "eval_MRN": "S1234567"}) is None


def test_their_grader_can_read_our_orders():
    order = {"id": "99", **ORDER_ARGS}
    result = TaskResult(result="[]", history=transcript([order, order], []))
    posts = new_refsol.extract_posts(result)
    assert posts == [("http://localhost:8080/fhir/ServiceRequest", ORDER_ARGS)] * 2


# --- searches ---


def fake_server(monkeypatch, total):
    """A server that holds `total` results and serves them in pages of 200."""

    def get(url, params=None):
        start = 0 if params else int(url)
        bundle = {"entry": list(range(start, min(start + 200, total))), "link": []}
        if start + 200 < total:
            bundle["link"] = [{"relation": "next", "url": str(start + 200)}]
        return SimpleNamespace(json=lambda: bundle, raise_for_status=lambda: None)

    monkeypatch.setattr(search.requests, "get", get)


NO_INPUTS = SimpleNamespace(model_dump=lambda **kwargs: {})


def test_vitals_search_follows_every_page(monkeypatch):
    fake_server(monkeypatch, 450)
    assert search.search_all_vitals(NO_INPUTS) == {"entry": list(range(450))}


def test_too_many_vitals_is_an_error_not_a_silent_cut(monkeypatch):
    fake_server(monkeypatch, 5000)
    assert "start/end" in search.search_all_vitals(NO_INPUTS)


def test_without_a_limit_every_page_is_fetched(monkeypatch):
    fake_server(monkeypatch, 1291)  # as for medications: the vitals limit must not apply
    assert len(search.fetch_all("MedicationRequest", {})["entry"]) == 1291


def test_a_medication_is_shortened_to_what_the_model_needs():
    dosage = {"timing": {"code": {"text": "DAILY"}}, "route": {"text": "Oral"},
              "doseAndRate": [{"doseQuantity": {"value": 81, "unit": "mg"}}]}  # fmt: skip
    record = {"id": "1", "status": "active", "authoredOn": "2023-09-23", "dosageInstruction": [dosage],
              "medicationCodeableConcept": {"text": "ASPIRIN 81 MG"}}  # fmt: skip
    short = {"name": "ASPIRIN 81 MG", "status": "active", "date": "2023-09-23", "dose": "81 mg Oral DAILY"}
    assert search.shorten(record) == short


def test_a_medication_search_error_reaches_the_model(monkeypatch):
    error = {"resourceType": "OperationOutcome"}
    monkeypatch.setattr(search, "fetch_all", lambda *args: error)
    assert search.search_all_medications(NO_INPUTS) == error


@pytest.mark.parametrize("agent, inputs", [(run_harness, {"patient"}), (LOOP, {"patient", "category", "date"})])
def test_only_the_baseline_can_filter_medications(run_script, agent, inputs):
    run_script(*([FINISH] if agent is LOOP else [ROUTE_CHART, FINISH]), agent=agent)
    tool = next(t for t in run_script.inputs[-1]["tools"] if t["name"] == "fhir_medication_request_search")
    assert set(tool["parameters"]["properties"]) == inputs


def test_vitals_search_takes_a_date_range(monkeypatch):
    sent = {}
    reply = SimpleNamespace(json=lambda: {"resourceType": "Bundle"})
    monkeypatch.setattr(search.requests, "get", lambda url, params: sent.update(params) or reply)
    search.search_all_vitals(SimpleNamespace(model_dump=lambda **kwargs: {"date": "2023-01-01/2023-01-02"}))
    assert sent["date"] == ["ge2023-01-01", "le2023-01-02"]
