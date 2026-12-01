"""Turn the model's answers into the four labels.

The reading rules live in prompts/outcome_system.md and prompts/timing_system.md. This module applies the assignment's
fixed policy to the answers: which outcome wins, which label pairs are valid, and the callback time.
"""
import re
from datetime import datetime

from .timeparse import days_later_at_11, format_ts, read_day_and_time, resolve, resolve_day

INVALID_LEAD = "Invalid Lead"
NOT_INTERESTED = "Not Interested"
APPOINTMENT_SCHEDULED = "Appointment Scheduled"
FOLLOW_UP_REQUIRED = "Follow-up Required"
UNABLE_TO_ASSESS = "Unable to Assess"

# Valid sub_disposition values for each disposition
PAIRS = {
    INVALID_LEAD: ["Test Enquiry", "Wrong Contact", "No Pain Need", "Policy Exclusion", "Outside Service Area"],
    NOT_INTERESTED: ["Do Not Contact", "Explicit Refusal"],
    APPOINTMENT_SCHEDULED: ["Rescheduled", "Online Consultation", "Clinic Visit"],
    UNABLE_TO_ASSESS: ["Incomplete Conversation"],
    FOLLOW_UP_REQUIRED: ["Family Discussion", "Cost Concern", "Travel Constraint", "Current Treatment",
                         "Treatment Concern", "Specific Callback", "Information Requested", "Vague Deferral",
                         "Further Discussion"],
}
LEAD_QUALITIES = ["High", "Medium", "Low", "Not Qualified", "Not Assessable"]
# The lead qualities each disposition can have (the assignment's policy, as in checked_lead_quality)
LEAD_QUALITY_FOR = {
    INVALID_LEAD: ["Not Qualified"],
    NOT_INTERESTED: ["Low"],
    APPOINTMENT_SCHEDULED: ["High", "Medium"],
    UNABLE_TO_ASSESS: ["Not Assessable"],
    FOLLOW_UP_REQUIRED: ["Medium", "Low", "Not Assessable"],
}
CLOSED_DISPOSITIONS = (INVALID_LEAD, NOT_INTERESTED, UNABLE_TO_ASSESS)  # no next call

# Follow-up reasons as (label, sub_checks key, rank). The lowest rank wins; rank 1 holds the blockers.
FOLLOW_UP_PRIORITY = [
    ("Family Discussion", "family_discussion", 1),
    ("Cost Concern", "cost_concern", 1),
    ("Travel Constraint", "travel_constraint", 1),
    ("Current Treatment", "current_treatment", 1),
    ("Treatment Concern", "treatment_concern", 1),
    ("Specific Callback", "specific_callback", 2),
    ("Information Requested", "information_requested", 3),
    ("Vague Deferral", "vague_deferral", 4),
    ("Further Discussion", "further_discussion", 5),
]

INVALID_LEAD_SUBS = {
    "test_enquiry": "Test Enquiry",
    "wrong_contact": "Wrong Contact",
    "no_pain_need": "No Pain Need",
    "under_15_exclusion": "Policy Exclusion",
    "outside_service_area": "Outside Service Area",
}
CONSULTATION_MODE_SUBS = {
    "clinic_visit": "Clinic Visit",
    "online_consultation": "Online Consultation",
    "rescheduled": "Rescheduled",
}

# "if it can be Saturday, we'll see" names a day without committing to it ("I'll see you" is a commitment)
HEDGE = re.compile(r"\b(i['’]ll|i will|we['’]ll|we will|let['’]s|let me) see\b(?!\s+you)", re.I)


def is_valid_pair(disposition: str, sub_disposition: str) -> bool:
    return sub_disposition in PAIRS.get(disposition, [])


def applies(checks: dict, name: str) -> bool:
    return bool(checks.get(name, {}).get("applies", False))


def final_refusal(disposition_checks: dict) -> bool:
    """A refusal that does not wait on something the agent still has to do."""
    return applies(disposition_checks, "unconditional_final_refusal") \
        and not disposition_checks.get("refusal_depends_on_agent", False)


# ---------------------------------------------------------------------------------------------- disposition and sub

def checked_disposition(outcome: dict) -> str:
    """The disposition from the separate checks, in the assignment's order."""
    dc = outcome.get("disposition_checks", {})
    qc = outcome.get("quality_checks", {})

    # Invalid Lead: a reason alone is not enough; it needs a quoted line, or the model's own label agreeing
    if dc.get("invalid_lead_reason", "none") != "none" and \
            (dc.get("invalid_lead_quote", "").strip() or outcome.get("direct_disposition") == INVALID_LEAD):
        return INVALID_LEAD
    if final_refusal(dc) and not applies(qc, "disputes_pain_care_need"):
        return NOT_INTERESTED
    if applies(dc, "confirmed_slot_day_and_time"):
        return APPOINTMENT_SCHEDULED
    if applies(dc, "meaningful_dialogue"):
        return FOLLOW_UP_REQUIRED
    return UNABLE_TO_ASSESS


def checked_sub_disposition(disposition: str, outcome: dict) -> str:
    """The sub_disposition that belongs to `disposition`, from the checks behind it. Raises KeyError when the checks
    do not name one (e.g. a booking whose mode is 'none'), instead of guessing."""
    dc = outcome.get("disposition_checks", {})
    if disposition == INVALID_LEAD:
        return INVALID_LEAD_SUBS[dc["invalid_lead_reason"]]
    if disposition == NOT_INTERESTED:
        return "Do Not Contact" if applies(dc, "do_not_contact_requested") else "Explicit Refusal"
    if disposition == APPOINTMENT_SCHEDULED:
        return CONSULTATION_MODE_SUBS[dc["consultation_mode"]]
    if disposition == UNABLE_TO_ASSESS:
        return "Incomplete Conversation"
    return follow_up_reason(outcome)


def follow_up_reason(outcome: dict) -> str:
    """The best flagged reason. The model's own pick decides between reasons of equal rank."""
    picked = outcome.get("direct_sub_disposition", "")
    sub_checks = outcome.get("sub_checks", {})
    flagged = [(label, rank) for label, key, rank in FOLLOW_UP_PRIORITY if applies(sub_checks, key)]
    if not flagged:
        return picked if picked in PAIRS[FOLLOW_UP_REQUIRED] else "Further Discussion"
    best = min(rank for _, rank in flagged)
    winners = [label for label, rank in flagged if rank == best]
    return picked if picked in winners else winners[0]


# ---------------------------------------------------------------------------------------------------- lead quality

def checked_lead_quality(disposition: str, outcome: dict, call_dt: datetime, booking_day: dict | None = None,
                         next_step: str | None = None) -> str:
    """Lead quality from the disposition and readiness signals. next_step None means there is no timing answer, so it
    is unknown whether the customer has a plan."""
    if disposition == INVALID_LEAD:
        return "Not Qualified"
    if disposition == UNABLE_TO_ASSESS:
        return "Not Assessable"
    if disposition == NOT_INTERESTED:
        return "Low"
    if disposition == APPOINTMENT_SCHEDULED:
        try:
            slot = resolve_day(booking_day, call_dt, None) if booking_day and call_dt else None
        except (OverflowError, ValueError, TypeError):  # an absurd day number from the model
            slot = None
        if slot is None:  # High and Medium depend on the day: do not guess it
            raise ValueError("the booked day is unknown, so High or Medium cannot be decided")
        return "Medium" if (slot - call_dt.date()).days > 6 else "High"

    qc = outcome.get("quality_checks", {})
    dispute_without_plan = (qc.get("pain_dispute_quote", "").strip() and next_step is not None
                            and not next_step.strip() and not final_refusal(outcome.get("disposition_checks", {})))
    if applies(qc, "disputes_pain_care_need") or dispute_without_plan:
        return "Not Assessable"
    only_enquiring = applies(qc, "only_enquiring_treated_elsewhere") \
        and not applies(outcome.get("sub_checks", {}), "cost_concern")  # a money worry shows interest in coming
    if applies(qc, "rejects_offered_treatment") or only_enquiring or applies(qc, "stated_delay_over_one_month"):
        return "Low"
    return "Medium"


# ---------------------------------------------------------------------------------------------------- next_call_at

def checked_day(day: dict, words: str) -> dict:
    """A weekday that is not in the quoted timing words was not said: use the day the words do name, if any.
    Catches 'tomorrow' encoded as a weekday name. Other day kinds, and answers without words, are left alone."""
    if day.get("kind") != "weekday" or not words.strip():
        return day
    if day.get("weekday", "none") != "none" and day["weekday"] in words.lower():
        return day
    return read_day_and_time(words)[0] or {"kind": "none"}


def agreed_callback(timing: dict, call_dt: datetime) -> datetime | None:
    """The agreed callback time, if it was confirmed, is not waiting on an event and names a usable day or time."""
    cc = timing.get("callback_check", {})
    if not cc.get("callback_confirmed", False) or cc.get("callback_tied_to_event", False):
        return None
    day = checked_day(cc.get("callback_day", {}), cc.get("timing_words", ""))
    at = cc.get("callback_time", {})
    if day.get("kind", "none") == "none" and at.get("kind", "none") == "none":
        return None
    return resolve(day, at, call_dt)


def customer_deferred(timing: dict) -> bool:
    """The customer put it off without committing to one specific day."""
    if timing.get("callback_check", {}).get("callback_tied_to_event", False):
        return True
    deferral = timing.get("deferral_check", {})
    step = deferral.get("customer_next_step_quote", "").strip()
    return bool(step and (not deferral.get("names_one_day", False) or HEDGE.search(step)))


def next_call_at(disposition: str, timing: dict | None, call_dt: datetime) -> str | None:
    """Closed calls have none. An agreed callback wins. A booking has none otherwise. A follow-up is 3 days later if
    the customer put it off, else the next day."""
    if disposition in CLOSED_DISPOSITIONS:
        return None
    timing = timing or {}  # no timing answer: nothing agreed
    callback = agreed_callback(timing, call_dt)
    if callback:
        return format_ts(callback)
    if disposition == APPOINTMENT_SCHEDULED:
        return None
    return format_ts(days_later_at_11(call_dt, 3 if customer_deferred(timing) else 1))


# ------------------------------------------------------------------------------------------------------ all four

def known_next_call_at(disposition: str, timing: dict | None, call_dt: datetime | None) -> str | None:
    """next_call_at, but raises instead of guessing when an open call lacks the call time or the timing answer."""
    if disposition in CLOSED_DISPOSITIONS:
        return None
    if call_dt is None:
        raise ValueError("call_started_at could not be read")
    if timing is None:
        raise ValueError("there is no timing answer")
    return next_call_at(disposition, timing, call_dt)


def label_call(outcome: dict, timing: dict | None, call_dt: datetime | None) -> tuple[dict, dict, list[str]]:
    """The four labels, where each came from, and what went wrong. Each label is settled on its own: by the rules;
    if they cannot, by the model's own label when it is a valid one; otherwise it is left empty (None). Never a fixed
    guess."""
    labels, source, problems = {}, {}, []

    def settle(field, rule, model_label=None):
        try:
            labels[field], source[field] = rule(), "rules"
            return
        except Exception as e:
            problems.append(f"{field}: {type(e).__name__}: {e}")
        labels[field], source[field] = (model_label, "model") if model_label is not None else (None, "empty")

    def given(disposition):
        if disposition is None:
            raise ValueError("there is no disposition")
        return disposition

    direct = outcome.get("direct_disposition")
    settle("disposition", lambda: checked_disposition(outcome), direct if direct in PAIRS else None)
    disposition = labels["disposition"]

    picked = outcome.get("direct_sub_disposition")
    settle("sub_disposition", lambda: checked_sub_disposition(given(disposition), outcome),
           picked if is_valid_pair(disposition, picked) else None)

    quality = outcome.get("direct_lead_quality")
    booking_day = timing.get("booking_check", {}).get("booking_day") if timing else None
    next_step = timing.get("deferral_check", {}).get("customer_next_step_quote", "") if timing else None
    settle("lead_quality",
           lambda: checked_lead_quality(given(disposition), outcome, call_dt, booking_day, next_step),
           quality if quality in LEAD_QUALITY_FOR.get(disposition, []) else None)

    settle("next_call_at", lambda: known_next_call_at(given(disposition), timing, call_dt))
    return labels, source, problems


def decide_labels(outcome: dict, timing: dict | None, call_dt: datetime) -> dict:
    """The four labels for one call, by the rules alone (raises if they cannot settle one). `timing` is None if the
    timing request failed."""
    disposition = checked_disposition(outcome)
    booking_day = timing.get("booking_check", {}).get("booking_day") if timing else None
    next_step = timing.get("deferral_check", {}).get("customer_next_step_quote", "") if timing else None
    return {
        "disposition": disposition,
        "sub_disposition": checked_sub_disposition(disposition, outcome),
        "lead_quality": checked_lead_quality(disposition, outcome, call_dt, booking_day, next_step),
        "next_call_at": next_call_at(disposition, timing, call_dt),
    }
