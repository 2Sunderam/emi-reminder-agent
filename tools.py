"""Tools the LLM can call during a reminder call.

Each tool receives `params.app_resources`, which is the `CallSession` for the
current call. Loan details are only ever returned by `verify_identity` after a
successful check, so the LLM cannot reveal them before verification.

Pipecat builds each tool's schema for the LLM from its signature and
docstring, so the docstrings below are written for the LLM to read.
"""

import asyncio
import re
from dataclasses import dataclass
from datetime import date, datetime

from loguru import logger

from pipecat.frames.frames import EndWorkerFrame, FunctionCallResultProperties, TTSSpeakFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.llm_service import FunctionCallParams

import database

MAX_VERIFICATION_ATTEMPTS = 2

OUTCOMES = [
    "will_pay_on_time",
    "already_paid",
    "promise_to_pay",
    "financial_hardship",
    "dispute",
    "wrong_number",
    "family_member_answered",
    "callback_requested",
    "borrower_ended_call",
    "verification_failed",
    "refused_to_pay",
    "call_screened",
    "voicemail",
    "no_response",
]


@dataclass
class CallSession:
    """Everything we know about one call while it is in progress."""

    borrower: dict
    verified: bool = False
    failed_verification_attempts: int = 0
    payment_link_sent: bool = False
    promise_to_pay_date: str | None = None
    outcome_recorded: bool = False
    borrower_messages_at_verification: int = 0
    silence_prompts: int = 0
    # Set by the silence timer once the borrower has ignored every check-in.
    borrower_unresponsive: bool = False


def count_borrower_messages(context: LLMContext) -> int:
    """How many times the borrower has spoken so far in this call.

    Read from the conversation itself, so it is right whether the borrower's
    words arrived as speech or, in text evals, as typed text.
    """
    return sum(
        1
        for message in context.get_messages()
        if isinstance(message, dict) and message.get("role") == "user"
    )


def build_outcome_record(
    session: CallSession,
    outcome: str,
    notes: str,
    escalate_to_human: bool = False,
) -> dict:
    return {
        "borrower_id": session.borrower["borrower_id"],
        "verified": session.verified,
        "outcome": outcome,
        "promise_to_pay_date": session.promise_to_pay_date,
        "payment_link_sent": session.payment_link_sent,
        "escalate_to_human": escalate_to_human,
        "notes": notes,
        "recorded_at": datetime.now().isoformat(timespec="seconds"),
    }


def _only_digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _normalise_words(text: str) -> str:
    """Lowercase, without punctuation, with single spaces. Keeps Hindi letters."""
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def borrower_said(context: LLMContext, words: str) -> bool:
    """Whether the borrower actually said these words at some point in the call."""
    quote = _normalise_words(words)
    if not quote:
        return False
    return any(
        isinstance(message, dict)
        and message.get("role") == "user"
        and isinstance(message.get("content"), str)
        and quote in _normalise_words(message["content"])
        for message in context.get_messages()
    )


def _message_text(message: dict) -> str:
    """The text of a conversation message, whether stored as a string or as parts."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def agent_mentioned(context: LLMContext, words: list[str]) -> bool:
    """Whether the agent has said any of these words so far in the call."""
    return any(
        isinstance(message, dict)
        and message.get("role") == "assistant"
        and any(word in _message_text(message).lower() for word in words)
        for message in context.get_messages()
    )


def _loan_details(borrower: dict) -> dict:
    due_date = date.fromisoformat(borrower["due_date"])
    overdue_days = database.days_overdue(borrower)
    return {
        "loan_type": borrower["loan_type"],
        "emi_amount_rupees": borrower["emi_amount"],
        # The LLM misreads Hindi numbers (it once said 39,900 for 38,900), so
        # the amount comes already written out, for the agent to say as is.
        "emi_amount_in_english_words": borrower["emi_amount_in_english_words"],
        "emi_amount_in_hindi_words": borrower["emi_amount_in_hindi_words"],
        "due_date": due_date.strftime("%A, %d %B %Y"),
        "is_overdue": overdue_days > 0,
        "days_overdue": overdue_days,
    }


async def verify_identity(params: FunctionCallParams, method: str, value: str, borrower_words: str):
    """Check the caller's identity before sharing any loan details.

    Call this only after the person has said their date of birth or the last
    four digits of their registered phone number. Only one is needed.

    Args:
        method: Which detail the person gave: "date_of_birth" or "phone_last4".
        value: What they said. A date of birth in YYYY-MM-DD format, converted
            from however they said it, or four digits for phone_last4.
        borrower_words: The person's exact words that contain the answer,
            copied from what they said, for example "four eight two one".
    """
    session: CallSession = params.app_resources
    borrower = session.borrower

    # A call without a usable answer does not cost the person an attempt. The LLM
    # stays quiet so it does not talk over the question it has just asked.
    if method not in ("date_of_birth", "phone_last4") or not value.strip():
        await params.result_callback(
            {
                "verified": False,
                "reason": 'method must be "date_of_birth" or "phone_last4", '
                "and value must be what the person said. Wait for their answer.",
            },
            properties=FunctionCallResultProperties(run_llm=False),
        )
        return

    # The LLM has called this with made-up details, in the same reply where it
    # asked for them. A value counts only if the borrower really said it.
    if not borrower_said(params.context, borrower_words):
        logger.info(f"Refused verify_identity: borrower never said {borrower_words!r}")
        await params.result_callback(
            {
                "verified": False,
                "reason": "The person has not said that. Wait for their answer.",
            },
            properties=FunctionCallResultProperties(run_llm=False),
        )
        return

    if session.failed_verification_attempts >= MAX_VERIFICATION_ATTEMPTS:
        await params.result_callback(
            {
                "verified": False,
                "attempts_left": 0,
                "instruction": "Too many failed attempts. Do not share any loan details. "
                "Politely end the call.",
            }
        )
        return

    if method == "date_of_birth":
        matches = value.strip() == borrower["date_of_birth"]
    else:
        matches = _only_digits(value) == borrower["phone_last4"]

    if matches:
        session.verified = True
        session.borrower_messages_at_verification = count_borrower_messages(params.context)
        logger.info(f"Borrower {borrower['borrower_id']} verified")
        await params.result_callback(
            {
                "verified": True,
                "loan": _loan_details(borrower),
                "next_step": "Remind them of the EMI, ask what they plan to do, "
                "then wait for their answer. Do not end the call yet.",
            }
        )
        return

    session.failed_verification_attempts += 1
    attempts_left = MAX_VERIFICATION_ATTEMPTS - session.failed_verification_attempts
    logger.info(f"Verification failed for {borrower['borrower_id']}, {attempts_left} left")

    if attempts_left > 0:
        next_step = "Politely ask them to try once more."
    else:
        next_step = (
            "Do not share any loan details. Apologise briefly, say goodbye, "
            "then call end_call with outcome verification_failed."
        )
    await params.result_callback(
        {"verified": False, "attempts_left": attempts_left, "next_step": next_step}
    )


async def send_payment_link(params: FunctionCallParams):
    """Send a payment link to the borrower's registered mobile number by SMS.

    Only call this after the borrower is verified and has agreed to receive it.
    """
    session: CallSession = params.app_resources

    if not session.verified:
        await params.result_callback(
            {"sent": False, "reason": "Borrower is not verified. Verify identity first."}
        )
        return

    # Stands in for a real SMS/payment gateway call, which can take a moment.
    await asyncio.sleep(1.5)

    session.payment_link_sent = True
    link = f"https://pay.lumenfinance.example/{session.borrower['borrower_id']}"
    logger.info(f"Payment link sent: {link}")
    await params.result_callback(
        {"sent": True, "sent_to": f"number ending {session.borrower['phone_last4']}"}
    )


async def record_promise_date(params: FunctionCallParams, promised_date: str):
    """Save the date the borrower has promised to pay by.

    Call this as soon as the borrower names a payment date, before confirming
    it back to them.

    Args:
        promised_date: The date in YYYY-MM-DD format, converted from however
            they said it, for example "next Friday" or "the 28th".
    """
    session: CallSession = params.app_resources

    if not session.verified:
        await params.result_callback(
            {"saved": False, "reason": "Borrower is not verified. Verify identity first."}
        )
        return

    try:
        promised = date.fromisoformat(promised_date.strip())
    except ValueError:
        await params.result_callback(
            {
                "saved": False,
                "reason": "That is not a valid date. Ask the borrower to say the date again.",
            }
        )
        return

    today = date.today()
    if promised < today:
        await params.result_callback(
            {
                "saved": False,
                "reason": f"{promised.strftime('%d %B %Y')} is in the past. "
                "Politely ask the borrower for a date from today onwards.",
            }
        )
        return

    session.promise_to_pay_date = promised.isoformat()
    logger.info(f"Promise to pay recorded for {session.promise_to_pay_date}")
    await params.result_callback(
        {
            "saved": True,
            "promised_date": promised.strftime("%A, %d %B %Y"),
            "days_from_today": (promised - today).days,
            "next_step": "Confirm the date back to the borrower in natural words.",
        }
    )


async def end_call(
    params: FunctionCallParams,
    outcome: str,
    notes: str,
    goodbye: str,
    escalate_to_human: bool = False,
):
    """Say a closing line, record the outcome of the call and hang up.

    The goodbye is spoken for you, so do not also write it in your reply.

    Args:
        goodbye: The last thing to say before hanging up, in the language of
            the call. One or two short sentences, for example "Thank you for
            your time, Rahul ji. Have a good day."
        outcome: One of: will_pay_on_time, already_paid, promise_to_pay,
            financial_hardship, dispute, wrong_number, family_member_answered,
            callback_requested, borrower_ended_call, verification_failed,
            refused_to_pay, call_screened, voicemail, no_response.
        notes: One or two sentences summarising the call for a human agent.
        escalate_to_human: True for disputes, financial hardship, refusals to
            pay, abusive calls, or when the borrower asks to speak to a person.
    """
    session: CallSession = params.app_resources

    # The LLM sometimes ends the call in the same reply where it reminds the
    # borrower and asks what they plan to do. The borrower must get to answer
    # first, unless they have gone silent.
    # Only the silence timer decides that a borrower is not responding. The LLM
    # once ended a call this way while still greeting the borrower.
    if outcome == "no_response" and not session.borrower_unresponsive:
        logger.info("Refused end_call: no_response before the borrower went silent")
        await params.result_callback(
            {"recorded": False, "reason": "The borrower has not gone silent. Wait for their reply."},
            properties=FunctionCallResultProperties(run_llm=False),
        )
        return

    borrower_replied = (
        count_borrower_messages(params.context) > session.borrower_messages_at_verification
    )
    if outcome != "no_response" and session.verified and not borrower_replied:
        logger.info("Refused end_call: the borrower has not replied to the reminder yet")
        await params.result_callback(
            {
                "recorded": False,
                "reason": "The borrower has not answered your reminder yet. Wait for their reply.",
            },
            properties=FunctionCallResultProperties(run_llm=False),
        )
        return

    if outcome not in OUTCOMES:
        await params.result_callback(
            {"recorded": False, "reason": f"Unknown outcome. Use one of: {', '.join(OUTCOMES)}"}
        )
        return

    # The LLM tended to close as soon as the borrower said they would pay,
    # without offering the payment link. It has to offer it at least once.
    link_offered = session.payment_link_sent or agent_mentioned(params.context, ["link", "लिंक"])
    if outcome == "will_pay_on_time" and not link_offered:
        logger.info("Refused end_call: will_pay_on_time before offering the payment link")
        await params.result_callback(
            {
                "recorded": False,
                "reason": "Offer the payment link before ending the call. "
                "If they decline it, you can then end the call.",
            }
        )
        return

    if outcome == "promise_to_pay" and session.promise_to_pay_date is None:
        await params.result_callback(
            {
                "recorded": False,
                "reason": "No promised date is saved. Ask the borrower for a date "
                "and call record_promise_date first.",
            }
        )
        return

    record = build_outcome_record(
        session,
        outcome=outcome,
        notes=notes,
        escalate_to_human=escalate_to_human,
    )
    database.save_outcome(record)
    session.outcome_recorded = True
    logger.info(f"Call outcome recorded: {record}")

    # The call is over, so the LLM must not reply to this result.
    await params.result_callback(
        {"recorded": True}, properties=FunctionCallResultProperties(run_llm=False)
    )
    # Speaking and hanging up happen here together, so the LLM cannot hang up
    # without a goodbye, or say goodbye and leave the line open. Both frames go
    # downstream in order, so the goodbye finishes playing before the call closes.
    await params.llm.push_frame(TTSSpeakFrame(goodbye))
    await params.llm.push_frame(EndWorkerFrame())


ALL_TOOLS = [verify_identity, record_promise_date, send_payment_link, end_call]
