"""A small SQLite record of every CreateContract attempt, for duplicate protection.

The flow for one attempt, keyed by a unique externalReference:

    submitting --(API answers with a contract number)--> created --(cancel)--> cancelled
        |--(API refuses, or the request never left)----> failed
        '--(timeout or server error: we cannot know)---> outcome_unknown

The row is written BEFORE the request is sent. So if the process crashes or times out,
there is a record that something may have been created, and the same reference is never
sent twice. No customer data is stored here: only references, codes and states.
"""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

SUBMITTING = "submitting"
CREATED = "created"
FAILED = "failed"
OUTCOME_UNKNOWN = "outcome_unknown"
CANCELLED = "cancelled"

SCHEMA = """
CREATE TABLE IF NOT EXISTS contracts (
    external_reference TEXT PRIMARY KEY,
    state              TEXT NOT NULL,
    target             TEXT NOT NULL,
    template_code      TEXT,
    contract_no        TEXT UNIQUE,
    note               TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
)
"""


class DuplicateSubmission(Exception):
    """This externalReference was already used: refusing to send it again."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Ledger:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._db:
            self._db.execute(SCHEMA)

    def start(self, reference: str, target: str, template_code: str) -> None:
        """Record an attempt before sending it. Fails if the reference was used before."""
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO contracts (external_reference, state, target, template_code,"
                    " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (reference, SUBMITTING, target, template_code, _now(), _now()),
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateSubmission(f"Reference {reference} was already submitted") from exc

    def _set(self, reference: str, state: str, **columns: str | None) -> None:
        sets = ", ".join(f"{name} = ?" for name in ("state", "updated_at", *columns))
        values = (state, _now(), *columns.values(), reference)
        with self._db:
            self._db.execute(f"UPDATE contracts SET {sets} WHERE external_reference = ?", values)

    def mark_created(self, reference: str, contract_no: str) -> None:
        self._set(reference, CREATED, contract_no=contract_no)

    def mark_failed(self, reference: str, note: str) -> None:
        self._set(reference, FAILED, note=note)

    def mark_outcome_unknown(self, reference: str, note: str) -> None:
        self._set(reference, OUTCOME_UNKNOWN, note=note)

    def mark_cancelled(self, contract_no: str) -> None:
        with self._db:
            self._db.execute(
                "UPDATE contracts SET state = ?, updated_at = ? WHERE contract_no = ?",
                (CANCELLED, _now(), contract_no),
            )

    def get(self, reference: str) -> dict | None:
        row = self._db.execute(
            "SELECT * FROM contracts WHERE external_reference = ?", (reference,)
        ).fetchone()
        return dict(row) if row else None

    def by_contract_no(self, contract_no: str) -> dict | None:
        row = self._db.execute(
            "SELECT * FROM contracts WHERE contract_no = ?", (contract_no,)
        ).fetchone()
        return dict(row) if row else None

    def unresolved(self) -> list[dict]:
        """Attempts whose outcome we do not know. Someone must check these by hand."""
        rows = self._db.execute(
            "SELECT * FROM contracts WHERE state IN (?, ?) ORDER BY created_at",
            (SUBMITTING, OUTCOME_UNKNOWN),
        ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        self._db.close()
