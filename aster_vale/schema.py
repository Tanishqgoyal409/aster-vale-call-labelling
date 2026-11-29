"""The answer formats of the two requests (OUTCOME_SCHEMA and TIMING_SCHEMA) and the checks on an answer.

The reading rules live in prompts/outcome_system.md and prompts/timing_system.md.
"""

from .timeparse import DAY_KINDS, TIME_KINDS, WEEKDAYS

INT = {"type": ["integer", "null"]}


def enum(values, description=""):
    return {"type": "string", "enum": values, **({"description": description} if description else {})}


def obj(description="", **props):
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props,
            **({"description": description} if description else {})}


def text(description):
    return {"type": "string", "description": description}


# ===================================================================================================
# ANSWER FORMATS
# ===================================================================================================

# ----------------------------------------------------------------------------------------------- request 1: outcome
OUTCOME_EVIDENCE = {"type": "array", "items": {"type": "string"},
                    "description": "Go through the WHOLE call, start to end. Chronological key lines as 'L<n> customer: ...' or 'L<n> agent: ...' (<=25 words each) covering need, booking offers/replies, blockers, refusals and final intent. Start every customer reason or doubt about booking, including mid-call ones, with 'REASON:'; never tag a question, an acknowledgement or a pain description."}

OUTCOME_FINAL_STATE_SUMMARY = {"type": "string",
                               "description": "1-2 sentences summarizing the customer's final operative stance and any unresolved blocker at call end."}

# Disposition checks - each with a transcript quote and an `applies` flag that Python reads
# Pattern: {quote: "...exact transcript line(s)...", applies: true/false}
DISPOSITION_CHECK_FIELD = obj(
    "Quote from transcript supporting or refuting this gate; Python sets applies.",
    quote={"type": "string", "description": "Exact transcript line(s) supporting or refuting this gate; '' if no relevant line."},
    applies={"type": "boolean", "description": "True if this gate applies at call end (Python verifies from quote)."},
)

DISPOSITION_CHECKS = obj(
    "Independent verification checks for each disposition gate: provide quote from transcript, Python evaluates applies.",
    invalid_lead_reason=enum(
        ["none", "test_enquiry", "wrong_contact", "no_pain_need", "under_15_exclusion", "outside_service_area"],
        "Definitive disqualification reason, or 'none'. Use 'none' unless a transcript line supports it. 'no_pain_need' only if no pain, joint, spine, nerve, muscle or stiffness problem is mentioned at all; other illnesses alongside a pain problem do not count."
    ),
    invalid_lead_quote=text("Transcript line(s) showing internal test, wrong person, no pain need, under 15, or outside service area; '' if none."),
    refusal_depends_on_agent={"type": "boolean", "description": "Answer before judging a refusal: does the customer's 'no' wait on something the agent has not done yet (an explanation, a price, a detail), so that they might still want it once given? A 'no' tied to 'only if you tell or show me' is true. false if there is no such condition or no refusal."},
    unconditional_final_refusal=obj(
        "Customer gave an unconditional final refusal of care or contact with no door left open (or cancelled a booking without rescheduling). Not a refusal: conditional pushback waiting on agent (wanting details/pricing first), postponing, or rejecting one treatment while leaving future contact open.",
        quote={"type": "string", "description": "Exact transcript line(s) showing customer's unconditional final refusal; '' if none."},
        applies={"type": "boolean", "description": "True if unconditional final refusal applies at call end (Python verifies from quote)."},
    ),
    do_not_contact_requested=obj(
        "Customer explicitly asked not to be called or to remove their number (explicit DNC request). This beats Explicit Refusal for sub-disposition.",
        quote={"type": "string", "description": "Exact transcript line(s) showing customer's explicit do-not-contact request; '' if none."},
        applies={"type": "boolean", "description": "True if do-not-contact was explicitly requested (Python verifies from quote)."},
    ),
    confirmed_slot_day_and_time=obj(
        "Both sides mutually confirmed a consultation with BOTH a specific day AND a specific time/window. Not a booking: mentioning only a day without a time, general intent to visit, or saying they will call later to confirm. A slot the customer accepts stays booked even if they also say they might come earlier or later; their last word on the slot decides.",
        quote={"type": "string", "description": "Exact transcript line(s) showing mutual confirmation of both day and time; '' if none."},
        applies={"type": "boolean", "description": "True if both day and time were confirmed for consultation (Python verifies from quote)."},
    ),
    consultation_mode=enum(
        ["none", "clinic_visit", "online_consultation", "rescheduled"],
        "Mode of confirmed consultation, or 'none' if not confirmed."
    ),
    meaningful_dialogue=obj(
        "Dialogue was intelligible and sufficient to assess intent (not immediate drop, silence, unintelligible audio, or unresolved caller identity).",
        quote={"type": "string", "description": "Exact transcript line(s) showing meaningful dialogue occurred; '' if none."},
        applies={"type": "boolean", "description": "True if dialogue was meaningful enough to assess intent (Python verifies from quote)."},
    ),
)

# Sub-checks - each Follow-up mid-subfield evaluated independently with description + applies
SUB_CHECKS = obj(
    "Independent mid-subfields evaluated at the final operative state: write each subfield's note before setting applies. A blocker applies only if it is a SOLID reason (a definite thing to deal with before booking), not a question, passing complaint or 'I need time'. Do NOT read arranging a visit as a blocker in itself, but a real difficulty in getting there, or being away, still counts while a day or callback is discussed; a passing travel-time remark does not. When a difficulty comes from the patient's health, that is the reason, not distance, time or fear.",
    family_discussion=obj(
        note={"type": "string", "description": "Quote/note if the customer still has to consult, talk, or get a second opinion or approval with family, about the treatment or with no topic stated. Counts even if days, times or a callback are mentioned with it. Does not count only if the relative is asked about their own time, leave, presence or travel, or about money or another matter, or if that relative is away or needed to bring them. '' if none."},
        applies={"type": "boolean", "description": "True only if that family consultation or approval is still pending at call end; false if the note is ''."},
    ),
    cost_concern=obj(
        note={"type": "string", "description": "Quote/note if a money worry or a payer approval is still open; '' if not."},
        applies={"type": "boolean", "description": "True if cost/financial approval is an operative blocker at call end."},
    ),
    travel_constraint=obj(
        note={"type": "string", "description": "Quote/note if the customer or patient cannot get there now or until a date (distance, transport, being away, work/business hours, no leave, clinic hours, or waiting for someone to be free to bring them); '' if not. Counts: a hard journey while no slot is confirmed, doubt whether they can make the trip, or being away now with a later likely visit day. NOT: waiting for a relative's opinion (that is Family Discussion)."},
        applies={"type": "boolean", "description": "True if travel/attendance logistics is an operative blocker at call end."},
    ),
    current_treatment=obj(
        note={"type": "string", "description": "Quote/note if the customer must first finish other care, or sort out another health problem, of any kind (even a short follow-up visit); '' if not."},
        applies={"type": "boolean", "description": "True if other care or another health problem must come first at call end."},
    ),
    treatment_concern=obj(
        note={"type": "string", "description": "Check every REASON line. Quote it if the customer wants to research the treatment, doubts it cures the cause or that the case can be taken, or pressed to know the treatment without an accepted answer, even if a later visit plan follows. Answered ordinary questions do not count. '' if not."},
        applies={"type": "boolean", "description": "True if treatment/clinical concern is an operative blocker at call end."},
    ),
    specific_callback=obj(
        note={"type": "string", "description": "Quote/note if a follow-up call with a specific day or time was agreed; '' if not."},
        applies={"type": "boolean", "description": "True if a dated/timed callback was agreed."},
    ),
    information_requested=obj(
        note={"type": "string", "description": "Quote/note if the customer asked for doctor profiles or treatment material and that is what remains; '' if not."},
        applies={"type": "boolean", "description": "True if customer requested clinical/doctor material to review."},
    ),
    vague_deferral=obj(
        note={"type": "string", "description": "Quote/note if the customer put it off with no reason and no day; '' if not."},
        applies={"type": "boolean", "description": "True if customer made an open-ended/vague deferral."},
    ),
    further_discussion=obj(
        note={"type": "string", "description": "Note if the call ended with no blocker, callback, material request or postponement; '' if not."},
        applies={"type": "boolean", "description": "True if call ended as general discussion only."},
    ),
)

# Quality checks - each with a transcript quote and an `applies` flag that Python reads
# Pattern: {quote: "...exact transcript line(s)...", applies: true/false}
QUALITY_CHECK_FIELD = obj(
    "Quote from transcript supporting or refuting this signal; Python sets applies.",
    quote={"type": "string", "description": "Exact transcript line(s) supporting or refuting this signal; '' if no relevant line."},
    applies={"type": "boolean", "description": "True if this signal applies at call end (Python verifies from quote)."},
)

QUALITY_CHECKS = obj(
    "Readiness risk signals: provide quote from transcript, Python evaluates applies.",
    pain_dispute_quote=text("If the customer ever says the problem is not pain or not what the clinic treats ('it isn't pain, it's something else'), copy that line, whatever happens later and even if the clinic does treat it; '' if they never say so."),
    disputes_pain_care_need=obj(
        "The customer says the problem is not pain or not what the clinic treats, AND the call ends with no booking interest and no final refusal. Judge the customer's own claim, even if the clinic does treat that problem. A refusal that depends on information the agent has not given is not final.",
        quote={"type": "string", "description": "Exact transcript line(s) showing customer disputes pain-care relevance; '' if none."},
        applies={"type": "boolean", "description": "True if customer disputes pain-care need and ends with no booking interest and no final refusal."},
    ),
    rejects_offered_treatment=obj(
        "Customer rejects the offered treatment leaving only a vague non-committal reply (no concrete return plan).",
        quote={"type": "string", "description": "Exact transcript line(s) showing customer rejects offered treatment with no concrete plan; '' if none."},
        applies={"type": "boolean", "description": "True if customer rejects offered treatment with no concrete return plan (Python verifies from quote)."},
    ),
    only_enquiring_treated_elsewhere=obj(
        "Customer is only enquiring while care continues elsewhere with no plan to visit Aster Vale.",
        quote={"type": "string", "description": "Exact transcript line(s) showing customer is enquiring while treated elsewhere with no visit plan; '' if none."},
        applies={"type": "boolean", "description": "True if customer is purely enquiring while continuing treatment elsewhere with no plan to visit (Python verifies from quote)."},
    ),
    stated_delay_over_one_month=obj(
        "Customer stated their own personal delay of more than ~1 month before consulting.",
        quote={"type": "string", "description": "Exact transcript line(s) showing customer states delay >1 month; '' if none."},
        applies={"type": "boolean", "description": "True if customer stated personal delay of more than ~1 month (Python verifies from quote)."},
    ),
)

# Final direct labels (decided after all checks)
DISPOSITION_ENUM = enum(
    ["Invalid Lead", "Not Interested", "Appointment Scheduled", "Follow-up Required", "Unable to Assess"],
    "Decide using evidence, final_state_summary, disposition_checks (Python evaluates quotes), and quality_checks.disputes_pain_care_need in strict order: (1) Invalid Lead if disposition_checks.invalid_lead_reason != 'none'; (2) Not Interested if disposition_checks.unconditional_final_refusal.applies is true and quality_checks.disputes_pain_care_need.applies is false; (3) Appointment Scheduled if disposition_checks.confirmed_slot_day_and_time.applies is true; (4) Follow-up Required if disposition_checks.meaningful_dialogue.applies is true; else (5) Unable to Assess."
)

SUB_DISPOSITION_ENUM = enum(
    [
        "Clinic Visit", "Online Consultation", "Rescheduled",
        "Family Discussion", "Cost Concern", "Travel Constraint", "Current Treatment", "Treatment Concern",
        "Specific Callback", "Information Requested", "Vague Deferral", "Further Discussion",
        "Explicit Refusal", "Do Not Contact",
        "Test Enquiry", "Wrong Contact", "No Pain Need", "Policy Exclusion", "Outside Service Area",
        "Incomplete Conversation"
    ],
    "Decide from direct_disposition and the upstream checks: Invalid Lead -> map disposition_checks.invalid_lead_reason; Not Interested -> Do Not Contact if disposition_checks.do_not_contact_requested.applies else Explicit Refusal; Appointment Scheduled -> map disposition_checks.consultation_mode; Unable to Assess -> Incomplete Conversation; Follow-up Required -> review all 9 sub_checks (description + applies) and pick the highest-priority operative factor (first keep only SOLID reasons: a family consultation, money problem or payer approval, inability to get there, other medical care first, or a treatment doubt; a question, passing complaint, 'I need time', callback or goodbye is not solid. Among solid ones take the LAST; if the last thing said is not solid, use the latest solid one; an office/employer/insurer step mentioned with a family talk is Cost Concern; active blockers family_discussion, cost_concern, travel_constraint, current_treatment, treatment_concern > specific_callback > information_requested > vague_deferral > further_discussion)."
)

LEAD_QUALITY_ENUM = enum(
    ["High", "Medium", "Low", "Not Qualified", "Not Assessable"],
    "Decide from direct_disposition and quality_checks (Python evaluates quotes): Invalid Lead -> Not Qualified; Unable to Assess -> Not Assessable; Not Interested -> Low; Appointment Scheduled -> High (0-6 days from call_started_at) or Medium (7+ days); Follow-up Required -> Not Assessable if quality_checks.disputes_pain_care_need.applies, else Low if any of quality_checks.{rejects_offered_treatment, only_enquiring_treated_elsewhere, stated_delay_over_one_month}.applies is true, else Medium."
)

OUTCOME_SCHEMA = obj(
    evidence=OUTCOME_EVIDENCE,
    final_state_summary=OUTCOME_FINAL_STATE_SUMMARY,
    disposition_checks=DISPOSITION_CHECKS,
    sub_checks=SUB_CHECKS,
    quality_checks=QUALITY_CHECKS,
    direct_disposition=DISPOSITION_ENUM,
    direct_sub_disposition=SUB_DISPOSITION_ENUM,
    direct_lead_quality=LEAD_QUALITY_ENUM,
)

# ----------------------------------------------------------------------------------------------- request 2: timing

# Day/Time part objects (inline, no $ref for Groq strict JSON schema compatibility)
DAY_PARTS = obj(
    "The day, week or month as spoken, as parts (never a computed date). A timing one side proposed and the other said yes to counts, even if vague words follow the yes. Unused parts are null or 'none'.",
    kind=enum(["none", "today", "tomorrow", "day_after_tomorrow", "in_n_days", "weekday", "next_week", "explicit_date", "in_one_month", "next_month"],
              "'next_week' = next week with no weekday named; 'next_month' and 'in_one_month' also count as timings. 'none' only if no day, week or month was given."),
    n=INT,
    weekday=enum(["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "none"]),
    qualifier=enum(["none", "this", "next"]),
    day_of_month=INT,
    month=INT,
    year=INT,
)

TIME_PARTS = obj(
    "The time as spoken, as parts. Unused parts are null or 'none'. For a window or 'after X', use the start.",
    kind=enum(["none", "clock", "part_of_day", "in_minutes", "in_hours"], "'none' only if no time was said."),
    hour=INT,
    minute=INT,
    meridiem=enum(["am", "pm", "none"]),
    part=enum(["morning", "lunch", "afternoon", "evening", "none"]),
    n=INT,
)

CALLBACK_CHECK = obj(
    "The LAST exchange about calling the customer again (not a consultation visit).",
    callback_confirmed={"type": "boolean", "description": "True if one side proposed a call and the other accepted, or the agent unconditionally promised one (e.g. 'I'll call you tomorrow') and the customer did not reject it. Stays true if the agent later repeats it and the customer replies about something else."},
    callback_tied_to_event={"type": "boolean", "description": "Judge only the LAST accepted timing for the CALL. False if it is on the calendar (day, time, week or month), whatever was said earlier. True only if the call itself waits for an event or condition. False for an undated promise, or an event that concerns only the customer's visit or travel."},
    timing_words={"type": "string", "description": "Exact words giving the timing of the AGENT's call (e.g. 'tomorrow afternoon', 'on Friday'); '' if none."},
    callback_day=DAY_PARTS,
    callback_time=TIME_PARTS,
)

DEFERRAL_CHECK = obj(
    "What the customer will do next.",
    customer_next_step_quote={"type": "string", "description": "Customer's last statement of what THEY will do next or how long before they do it. A stated delay ('not now, maybe in a few months') or an 'okay' to 'tell me when you can come' counts. '' only if none: a question, complaint, dismissal, request or condition on the agent is not a next step, unless joined to what the customer will do afterwards."},
    names_one_day={"type": "boolean", "description": "True only if that next step commits to one specific day; false for a range, a week, an event or no timing."},
)

BOOKING_CHECK = obj(
    "Confirmed consultation slot only (not a callback). booking_day kind 'none' if no day and time were both confirmed.",
    booking_day=DAY_PARTS,
)

TIMING_SCHEMA = obj(
    callback_check=CALLBACK_CHECK,
    deferral_check=DEFERRAL_CHECK,
    booking_check=BOOKING_CHECK,
)


# ----------------------------------------------------------------------------------------------- checks on an answer
def schema_error(value, schema: dict, path: str = "answer") -> str | None:
    """The first way `value` breaks the schema at any depth, or None. Strict mode is not relied on alone."""
    python = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "null": type(None)}
    kinds = schema.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if kinds and not any(isinstance(value, python[k]) for k in kinds):
        return f"{path} has the wrong type"
    if "enum" in schema and value not in schema["enum"]:
        return f"{path} is not an allowed value"
    if "required" in schema:
        if not isinstance(value, dict):
            return f"{path} is not an object"
        if missing := set(schema["required"]) - value.keys():
            return f"{path} is missing {sorted(missing)}"
    for key, child in schema.get("properties", {}).items():
        if key in value and (error := schema_error(value[key], child, f"{path}.{key}")):
            return error
    if "items" in schema:
        for item in value:
            if error := schema_error(item, schema["items"], f"{path}[]"):
                return error
    return None


def is_blank(answer: dict) -> bool:
    """The model skipped reading the call: it returned the evidence list empty."""
    return answer.get("evidence") == []
