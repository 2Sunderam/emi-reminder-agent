"""Reads borrowers and stores call outcomes, using plain JSON files.

Kept behind small functions so the storage can later move to SQLite
without touching the rest of the code.
"""

import json
import os
from datetime import date
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
BORROWERS_FILE = DATA_DIR / "borrowers.json"
# Eval runs point this elsewhere so their records stay apart from real calls.
OUTCOMES_FILE = Path(os.getenv("OUTCOMES_FILE", DATA_DIR / "call_outcomes.json"))


def load_borrowers() -> list[dict]:
    with BORROWERS_FILE.open() as file:
        return json.load(file)


def get_borrower(borrower_id: str) -> dict | None:
    for borrower in load_borrowers():
        if borrower["borrower_id"] == borrower_id:
            return borrower
    return None


def days_overdue(borrower: dict, today: date | None = None) -> int:
    """Days past the due date, or 0 if the EMI is not yet due.

    Computed from the due date rather than stored, so it never goes stale.
    """
    today = today or date.today()
    due_date = date.fromisoformat(borrower["due_date"])
    return max((today - due_date).days, 0)


def save_outcome(outcome: dict) -> None:
    outcomes = []
    if OUTCOMES_FILE.exists():
        with OUTCOMES_FILE.open() as file:
            outcomes = json.load(file)

    outcomes.append(outcome)

    OUTCOMES_FILE.parent.mkdir(parents=True, exist_ok=True)
    with OUTCOMES_FILE.open("w") as file:
        json.dump(outcomes, file, indent=2)
