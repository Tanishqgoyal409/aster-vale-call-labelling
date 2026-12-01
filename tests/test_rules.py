"""The Python rules that turn model answers into labels."""
from datetime import datetime

import pytest

from aster_vale.rules import (APPOINTMENT_SCHEDULED, CONSULTATION_MODE_SUBS, FOLLOW_UP_REQUIRED, INVALID_LEAD,
                              INVALID_LEAD_SUBS, NOT_INTERESTED, PAIRS, checked_day, checked_disposition,
                              checked_lead_quality, checked_sub_disposition, customer_deferred, decide_labels,
                              is_valid_pair, label_call, next_call_at)
from aster_vale.schema import OUTCOME_SCHEMA, TIMING_SCHEMA, schema_error
from aster_vale.timeparse import parse_call_time
from helpers import answer

WHEN = parse_call_time("2026-11-09T14:00:00+05:30")  # a Monday


def outcome(**checks):
    o = answer("outcome")
    for name, value in checks.items():
        if isinstance(value, bool):
            o["disposition_checks"][name] = value if name == "refusal_depends_on_agent" else {"applies": value}
        else:
            o["disposition_checks"][name] = value
    return o


def timing(confirmed=False, kind="none", words="", step="", one_day=False, tied=False, **day):
    t = answer("timing")
    t["callback_check"].update(callback_confirmed=confirmed, callback_tied_to_event=tied, timing_words=words)
    t["callback_check"]["callback_day"].update(kind=kind, **day)
    t["deferral_check"].update(customer_next_step_quote=step, names_one_day=one_day)
    return t


def test_refusal_waiting_on_the_agent_is_follow_up():
    assert checked_disposition(outcome(unconditional_final_refusal=True, refusal_depends_on_agent=True)) \
        == FOLLOW_UP_REQUIRED
    assert checked_disposition(outcome(unconditional_final_refusal=True)) == NOT_INTERESTED


@pytest.mark.parametrize("quote, direct, expected", [
    ("", APPOINTMENT_SCHEDULED, APPOINTMENT_SCHEDULED),  # unsupported reason is ignored
    ("L3 customer: wrong number", APPOINTMENT_SCHEDULED, INVALID_LEAD),
    ("", INVALID_LEAD, INVALID_LEAD),
])
def test_invalid_lead_needs_a_quote_or_agreement(quote, direct, expected):
    o = outcome(invalid_lead_reason="no_pain_need", invalid_lead_quote=quote, confirmed_slot_day_and_time=True)
    o["direct_disposition"] = direct
    assert checked_disposition(o) == expected


def test_sub_disposition_comes_from_the_checks_even_when_the_model_label_disagrees():
    o = outcome(unconditional_final_refusal=True, do_not_contact_requested=True)
    o["direct_disposition"], o["direct_sub_disposition"] = FOLLOW_UP_REQUIRED, "Cost Concern"
    labels = decide_labels(o, None, WHEN)
    assert (labels["disposition"], labels["sub_disposition"]) == (NOT_INTERESTED, "Do Not Contact")


def test_blockers_beat_other_reasons_and_the_model_pick_decides_between_blockers():
    o = outcome()
    for name in ("family_discussion", "travel_constraint", "specific_callback"):
        o["sub_checks"][name]["applies"] = True
    o["direct_sub_disposition"] = "Travel Constraint"
    assert checked_sub_disposition(FOLLOW_UP_REQUIRED, o) == "Travel Constraint"
    o["direct_sub_disposition"] = "Specific Callback"
    assert checked_sub_disposition(FOLLOW_UP_REQUIRED, o) == "Family Discussion"


@pytest.mark.parametrize("disposition", ["Not Interested", "Follow-up Required", "Unable to Assess"])
def test_the_pair_is_always_valid(disposition):
    assert is_valid_pair(disposition, checked_sub_disposition(disposition, {}))


@pytest.mark.parametrize("disposition", ["Invalid Lead", "Appointment Scheduled"])
def test_a_sub_disposition_the_checks_do_not_name_is_not_guessed(disposition):
    with pytest.raises(KeyError):
        checked_sub_disposition(disposition, outcome(consultation_mode="none"))


def test_every_schema_code_has_a_sub_disposition():
    checks = OUTCOME_SCHEMA["properties"]["disposition_checks"]["properties"]
    assert set(checks["invalid_lead_reason"]["enum"]) - {"none"} == set(INVALID_LEAD_SUBS)
    assert set(checks["consultation_mode"]["enum"]) - {"none"} == set(CONSULTATION_MODE_SUBS)
    assert set(INVALID_LEAD_SUBS.values()) == set(PAIRS[INVALID_LEAD])
    assert set(CONSULTATION_MODE_SUBS.values()) == set(PAIRS[APPOINTMENT_SCHEDULED])


def booked(mode="none", picked="Clinic Visit", quality="High"):
    o = outcome(confirmed_slot_day_and_time=True, consultation_mode=mode)
    o["direct_disposition"], o["direct_sub_disposition"], o["direct_lead_quality"] = \
        APPOINTMENT_SCHEDULED, picked, quality
    return o


def test_a_label_the_rules_cannot_settle_comes_from_the_model_if_valid_else_is_empty():
    labels, source, problems = label_call(booked(picked="Online Consultation"), timing(), WHEN)
    assert labels["sub_disposition"] == "Online Consultation" and source["sub_disposition"] == "model"
    assert labels["lead_quality"] == "High" and source["lead_quality"] == "model"  # no booked day in the timing answer
    assert any(p.startswith("sub_disposition: KeyError") for p in problems)
    labels, source, _ = label_call(booked(picked="Travel Constraint", quality="Low"), timing(), WHEN)
    assert labels["sub_disposition"] is None and source["sub_disposition"] == "empty"  # not a booking label
    assert labels["lead_quality"] is None and source["lead_quality"] == "empty"  # not a booking quality
    assert source["disposition"] == "rules" and labels["next_call_at"] is None


def test_an_open_call_without_timing_or_call_time_gets_no_next_call():
    o = outcome(meaningful_dialogue=True)
    for t, when in ((None, WHEN), (timing(), None)):
        labels, source, problems = label_call(o, t, when)
        assert labels["next_call_at"] is None and source["next_call_at"] == "empty" and problems
    labels, source, problems = label_call(outcome(unconditional_final_refusal=True), None, None)
    assert labels["next_call_at"] is None and source["next_call_at"] == "rules"  # closed: no next call is the rule


def test_a_money_worry_is_not_only_enquiring():
    o = {"quality_checks": {"only_enquiring_treated_elsewhere": {"applies": True}},
         "sub_checks": {"cost_concern": {"applies": True}}}
    assert checked_lead_quality(FOLLOW_UP_REQUIRED, o, WHEN) == "Medium"
    o["sub_checks"]["cost_concern"]["applies"] = False
    assert checked_lead_quality(FOLLOW_UP_REQUIRED, o, WHEN) == "Low"


@pytest.mark.parametrize("booking, expected", [({"kind": "tomorrow"}, "High"), ({"kind": "in_n_days", "n": 20}, "Medium")])
def test_booked_lead_quality(booking, expected):
    assert checked_lead_quality(APPOINTMENT_SCHEDULED, {}, WHEN, booking) == expected


@pytest.mark.parametrize("booking", [{"kind": "in_n_days", "n": 10 ** 12}, None])  # an absurd or missing day
def test_booked_lead_quality_is_not_guessed_without_a_day(booking):
    with pytest.raises(ValueError, match="booked day is unknown"):
        checked_lead_quality(APPOINTMENT_SCHEDULED, {}, WHEN, booking)


def test_next_call():
    assert next_call_at(NOT_INTERESTED, timing(True, "tomorrow"), WHEN) is None
    assert next_call_at(FOLLOW_UP_REQUIRED, timing(True, "tomorrow"), WHEN) == "2026-11-10T11:00:00+05:30"
    assert next_call_at(FOLLOW_UP_REQUIRED, timing(step="I'll see"), WHEN) == "2026-11-12T11:00:00+05:30"
    assert next_call_at(FOLLOW_UP_REQUIRED, None, WHEN) == "2026-11-10T11:00:00+05:30"
    assert next_call_at(APPOINTMENT_SCHEDULED, timing(), WHEN) is None


def test_an_absurd_number_from_the_model_does_not_crash():
    bad = timing(True, "in_n_days", n=10 ** 12)
    assert next_call_at(FOLLOW_UP_REQUIRED, bad, WHEN) == "2026-11-10T11:00:00+05:30"


def test_weekday_nobody_said_is_replaced_by_the_said_day():
    tuesday = {"kind": "weekday", "weekday": "tuesday"}
    assert checked_day(tuesday, "tomorrow afternoon")["kind"] == "tomorrow"
    assert checked_day(tuesday, "I'll give you a call back")["kind"] == "none"
    assert checked_day(tuesday, "on Tuesday") == tuesday and checked_day(tuesday, "") == tuesday


def test_a_hedged_day_still_counts_as_putting_it_off():
    assert customer_deferred(timing(step="If it can be on Saturday, we'll see.", one_day=True))
    assert not customer_deferred(timing(step="Okay, I will see you tomorrow.", one_day=True))


def test_wrong_shapes_are_rejected():
    good = answer("timing")
    assert schema_error(good, TIMING_SCHEMA) is None
    renamed = answer("timing")
    renamed["callback_check"]["day"] = renamed["callback_check"].pop("callback_day")
    assert "callback_day" in schema_error(renamed, TIMING_SCHEMA)
    wrong_value = answer("timing")
    wrong_value["booking_check"]["booking_day"]["kind"] = "Friday"
    assert schema_error(wrong_value, TIMING_SCHEMA)
