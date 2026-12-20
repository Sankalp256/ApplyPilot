import sqlite3
from datetime import datetime, timezone

from . import config


# matched   -> passed the fit filter, waiting for your review
# approved  -> you approved it; `apply` will open it
# skipped   -> you declined it during review
# applied   -> submitted
# manual    -> needs you to apply yourself (e.g. Workday account required)
# failed    -> automation error; see notes
# duplicate -> same company + title as a job already listed
# rejected  -> filtered out as low fit (never shown in review)
FINAL_STATUSES = {"approved", "skipped", "applied", "manual", "failed", "duplicate"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    company TEXT, ats TEXT, title TEXT, location TEXT,
    url TEXT, apply_url TEXT,
    score INTEGER, reasons TEXT, status TEXT, notes TEXT,
    first_seen TEXT, updated TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    config.ACTIVE.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.ACTIVE.db)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert(conn, job: dict, score: int, reasons: list[str], status: str) -> bool:
    """Insert or refresh a job. Returns True if this job is newly matched."""
    row = conn.execute("SELECT status FROM jobs WHERE id = ?", (job["id"],)).fetchone()
    if row and row["status"] in FINAL_STATUSES:
        return False
    if status == "matched":
        # Companies often post the same role several times (one per office); keep only the first.
        twin = conn.execute(
            "SELECT id FROM jobs WHERE company = ? AND lower(title) = lower(?) AND id != ? "
            "AND status IN ('matched','approved','applied','skipped','manual')",
            (job["company"], job["title"], job["id"]),
        ).fetchone()
        if twin:
            status = "duplicate"
            reasons = reasons + [f"same role as {twin['id']}"]
    now = _now()
    conn.execute(
        """INSERT INTO jobs (id, company, ats, title, location, url, apply_url, score, reasons, status, notes, first_seen, updated)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
           ON CONFLICT(id) DO UPDATE SET title=excluded.title, location=excluded.location, url=excluded.url,
             apply_url=excluded.apply_url, score=excluded.score, reasons=excluded.reasons,
             status=excluded.status, updated=excluded.updated""",
        (job["id"], job["company"], job["ats"], job["title"], job["location"], job["url"], job["apply_url"],
         score, "; ".join(reasons), status, now, now),
    )
    return status == "matched" and (row is None or row["status"] != "matched")


def set_status(conn, job_id: str, status: str, notes: str = "") -> None:
    conn.execute("UPDATE jobs SET status = ?, notes = ?, updated = ? WHERE id = ?", (status, notes, _now(), job_id))
    conn.commit()


def by_status(conn, *statuses: str) -> list[sqlite3.Row]:
    marks = ",".join("?" * len(statuses))
    return conn.execute(
        f"SELECT * FROM jobs WHERE status IN ({marks}) ORDER BY score DESC, company", statuses
    ).fetchall()
