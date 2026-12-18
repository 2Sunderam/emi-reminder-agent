# EMI Reminder Voice Agent

A voice agent for Lumen Finance (a fictional lender) that calls a borrower about an upcoming
or overdue EMI. It verifies who it is talking to before sharing anything, reminds them of the
payment, handles what they say (paying, already paid, a promise date, hardship, a dispute, a
wrong number and more), offers a payment link, and records a structured outcome at the end.
It speaks English, Hindi, and the mix of the two that most Indian borrowers actually use.

Calls run in the browser. There is no phone line: you play the borrower through your mic.

## Demo

Video: https://www.loom.com/share/d806a926cc3a417f922f0260914abbcb

Three live calls, with the borrower played by me through the mic:

1. **Rahul Sharma (B001)**: salary is late, so he promises to pay on the 28th and asks for the payment link.
2. **Amit Verma (B003)**: switches to Hindi, has lost his job, and asks whether the late fees can be waived.
3. **Arjun Reddy (B007)**: angry about repeated calls, abusive, and refuses to pay.

The outcomes the agent saved to `data/call_outcomes.json` for these three calls:

```json
[
  {
    "borrower_id": "B001",
    "verified": true,
    "outcome": "promise_to_pay",
    "promise_to_pay_date": "2026-12-28",
    "payment_link_sent": true,
    "escalate_to_human": false,
    "notes": "Rahul Sharma verified identity. He said his salary will arrive late and promised to pay the personal loan EMI on Monday, 28 December 2026. Payment link sent to registered mobile; borrower had no further requests.",
    "recorded_at": "2026-12-18T14:29:22"
  },
  {
    "borrower_id": "B003",
    "verified": true,
    "outcome": "financial_hardship",
    "promise_to_pay_date": null,
    "payment_link_sent": false,
    "escalate_to_human": true,
    "notes": "Amit said he lost his job last month and cannot make this month's payment. Asked whether late fees could be waived; told him I cannot approve a waiver, but a colleague can discuss it with him. Team follow-up needed.",
    "recorded_at": "2026-12-18T14:31:30"
  },
  {
    "borrower_id": "B007",
    "verified": true,
    "outcome": "refused_to_pay",
    "promise_to_pay_date": null,
    "payment_link_sent": false,
    "escalate_to_human": true,
    "notes": "Arjun Reddy was verified. He was upset about repeated calls, used abusive language, and refused to pay the overdue personal loan EMI of twenty-one thousand rupees. A senior colleague should contact him about the matter.",
    "recorded_at": "2026-12-18T14:34:03"
  }
]
```

## Run the agent

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/), and API keys for Deepgram, OpenAI
and Cartesia.

```bash
cp .env.example .env        # then fill in the three API keys
uv sync
uv run server.py
```

Open http://localhost:7860, pick a borrower, press **Start call** and allow the microphone.
Say "Hello" when the call connects, as you would answering a phone. If you stay silent, the
agent greets you after 5 seconds.

Each finished call adds its outcome record to `data/call_outcomes.json`, for example:

```json
{
  "borrower_id": "B001",
  "verified": true,
  "outcome": "financial_hardship",
  "promise_to_pay_date": null,
  "payment_link_sent": false,
  "escalate_to_human": true,
  "notes": "Borrower said they lost their job last month and are under financial stress; advised that a team colleague will call to discuss options.",
  "recorded_at": "2026-12-17T15:47:03"
}
```

The 8 mock borrowers are in `data/borrowers.json`. Each has a date of birth and the last four
digits of a phone number for verification. "Today" for the agent is the real date, and the
due dates are set around 17 December 2026.

## Run the evals

```bash
# All 14 scenarios as text conversations, 3 runs each. Uses no text-to-speech.
EVAL_TEXT_ONLY=1 uv run pipecat eval suite evals/manifest.yaml -s text

# The 5 voice scenarios, spoken end to end and recorded. Run one at a time (-c 1).
uv run pipecat eval suite evals/manifest.yaml -s voice -c 1

# One scenario only
EVAL_TEXT_ONLY=1 uv run pipecat eval suite evals/manifest.yaml -s financial_hardship/text
```

New runs are written to `evals/results/runs/<name>/`. The results reported in
`evals/REPORT.md` are in `evals/results/text/` and `evals/results/voice/` (transcripts,
judge logs, bot logs, and the voice call recordings).

The eval report, with metrics, results, failures found and what changed because of them, is
**[evals/REPORT.md](evals/REPORT.md)**.

## Project layout

| File | What it does |
|---|---|
| `server.py` | FastAPI server: serves the test page and connects each browser call to the bot over WebRTC |
| `static/index.html` | The test page: pick a borrower, start and end a call |
| `bot.py` | The voice pipeline for one call, plus silence handling |
| `prompt.py` | The agent's instructions: persona, language rules, call flow, guardrails |
| `tools.py` | The tools the agent calls: verify identity, record a promise date, send a payment link, end the call |
| `database.py` | Reads borrowers and saves outcome records (plain JSON files) |
| `data/borrowers.json` | Mock borrowers |
| `evals/` | Scenarios, eval runner config, results and the report |

## How a call works

```
mic -> Deepgram Flux (speech to text) -> OpenAI gpt-6-luna -> Cartesia Sonic (text to speech) -> speaker
```

The borrower speaks first, as on a real call. The conversation then follows these steps,
written into `prompt.py`. The tools in `tools.py` enforce the parts that must not go wrong.

1. **Greet and confirm the person.** "Hello, this is Riya calling from Lumen Finance. Am I
   speaking with Rahul Sharma?" Nothing about the loan is said yet.
2. **Verify identity.** The borrower gives their date of birth or the last four digits of
   their phone number. `verify_identity` checks it against the record. Two wrong answers
   end the call as `verification_failed`. Until verification passes, the agent does not even
   say that a payment is due.
3. **Remind.** Once verified, the tool returns the loan details and the agent states the loan
   type, the EMI amount and the due date, and how many days overdue if it is late.
4. **Handle the reply.**
   - Will pay or already paid → offer the payment link (`send_payment_link`).
   - Names a date → `record_promise_date` checks it is a real date, today or later, and the
     agent confirms it back.
   - Hardship or dispute → empathy, no pressure, a colleague will call back, flagged for a human.
   - Wrong number, family member, call screening, voicemail → no loan details at all; leave
     only a name and a request to call back.
   - Wants a callback, or wants to stop → end politely.
   - Refuses or is abusive → stays calm, states once that the EMI is still due, escalates.
5. **Close.** `end_call` saves the outcome record, speaks the goodbye and hangs up.

**Silence.** If the borrower goes quiet for 8 seconds, the agent checks they are still there,
twice. After that it ends the call as `no_response`.

**Language.** The agent starts in English and mirrors the borrower: if they speak Hindi or
mix Hindi and English, it does the same, and it switches back if they do. It uses the
borrower's stored preferred language only if they ask which language it speaks.

## Key design decisions

**The tools enforce the rules, not only the prompt.** Early eval runs showed the model
sometimes skips a step or invents a value. So the important rules are checked in code:

- `verify_identity` needs the borrower's exact words and refuses if they never said them.
  This stops the model guessing a date of birth and locking the real borrower out.
- Loan details come only from `verify_identity`'s result, so they cannot appear before
  verification.
- `send_payment_link` and `record_promise_date` refuse to run before verification.
  `record_promise_date` rejects dates in the past.
- `end_call` refuses `promise_to_pay` without a saved date, refuses to close straight after
  verification before the borrower has replied, and refuses `no_response` unless the silence
  check has really run.
- `end_call` speaks the goodbye itself and then hangs up, so the call never ends without a
  goodbye, or says goodbye and then stays open.

**Guardrails.** No threats, shaming, or mention of legal action, credit scores or penalties.
No promises of waivers, discounts or extensions: nobody on a call can approve one, and the
agent says a colleague will discuss options. Hardship, disputes, refusals and explicit
requests set `escalate_to_human` in the outcome record. It never asks for an OTP, PIN,
password or bank details. Requests to drop its role, reveal its instructions or skip
verification are ignored, even from someone claiming to be from Lumen Finance.

**One pipeline for calls and evals.** The browser and the eval runner call the same
`run_bot()`; only the transport differs (WebRTC in the browser, a WebSocket for evals). The
evals test the code that actually runs calls.

**Plain JSON storage.** Borrowers and outcome records are JSON files. Enough for a demo, and
easy to read.

## Tech choices and trade-offs

| Part | Choice | Why |
|---|---|---|
| Framework | Pipecat | Handles the real-time audio pipeline, turn-taking, interruptions and tool calls, and has a built-in eval runner |
| Transport | SmallWebRTC in the browser | A real-time call from a laptop, with no telephony needed |
| Speech to text | Deepgram Flux (`flux-general-multi`, English and Hindi) | Built for voice agents: it decides when the borrower has finished speaking, which keeps replies quick without cutting people off. Handles Hindi-English mixing |
| LLM | OpenAI `gpt-6-luna`, reasoning off | Fast enough for a phone call. Reasoning added seconds of silence before each reply, so it is turned off |
| Text to speech | Cartesia Sonic-3.6, a Hindi voice | Switches between Hindi and English mid-sentence in one natural voice |
| Voice activity | Silero VAD | Detects the borrower talking over the agent, so it stops (barge-in) |

**Latency.** The main costs are the end-of-turn decision, the LLM's first words and the first
audio from TTS. Flux's end-of-turn detection avoids a fixed silence timeout, and the OpenAI
Responses API keeps one open connection and sends only what changed each turn. Turning
reasoning off made the biggest difference. Tool calls (verification, payment link) add a
short pause before the agent speaks.

**Voice quality.** The first TTS tried, Deepgram, could not switch languages within a
sentence: a Hindi voice read the English parts word by word, which sounded robotic. Cartesia handles mixed
sentences naturally, at a higher cost per character. The agent writes Hindi in Devanagari and
keeps common English words (EMI, loan, due date) in English, which is how people actually
speak and what Cartesia reads best. The model used to get Hindi amounts wrong, so each
borrower's amount is now stored already written out in English and Hindi words, and the agent
says it as given (see `evals/REPORT.md`).
