import sqlite3
import threading
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Tuple, Dict, Any


DB_PATH = "reminders.db"


STATUS_PENDING = "Ожидает"
STATUS_DONE = "Готово"
STATUS_OVERDUE = "Просрочено"
STATUS_CANCELED = "Отменено"


class Database:
    """Thread-safe SQLite access wrapper for reminders storage."""

    def __init__(self, db_path: str = DB_PATH) -> None:
        self._db_path = db_path
        # check_same_thread False allows using the same connection across threads
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT,
                    due_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'Ожидает',
                    notified INTEGER NOT NULL DEFAULT 0,
                    repeat_interval TEXT
                )
                """
            )
            # Backfill/migrate if column missing
            cols = {row[1] for row in self._conn.execute("PRAGMA table_info(reminders)").fetchall()}
            if "repeat_interval" not in cols:
                self._conn.execute("ALTER TABLE reminders ADD COLUMN repeat_interval TEXT")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_reminders_status ON reminders(status)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_reminders_due_at ON reminders(due_at)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_reminders_repeat ON reminders(repeat_interval)"
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # CRUD operations
    def add_reminder(
        self,
        title: str,
        description: str,
        due_at: datetime,
        status: str = STATUS_PENDING,
        repeat_interval: Optional[str] = None,
    ) -> int:
        due_iso = self._to_iso(due_at)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO reminders(title, description, due_at, status, repeat_interval) VALUES (?, ?, ?, ?, ?)",
                (title, description, due_iso, status, repeat_interval),
            )
            return int(cur.lastrowid)

    def delete_reminder(self, reminder_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))

    def update_status(self, reminder_id: int, status: str) -> None:
        with self._lock, self._conn:
            # When status changes, clear notified flag so future status-based actions are clean
            self._conn.execute(
                "UPDATE reminders SET status = ?, notified = CASE WHEN ? = 'Ожидает' THEN 0 ELSE notified END WHERE id = ?",
                (status, status, reminder_id),
            )

    def list_reminders(self, status_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if status_filter:
                cur = self._conn.execute(
                    "SELECT * FROM reminders WHERE status = ? ORDER BY due_at ASC, id ASC",
                    (status_filter,),
                )
            else:
                cur = self._conn.execute(
                    "SELECT * FROM reminders ORDER BY due_at ASC, id ASC"
                )
            rows = cur.fetchall()
            return [dict(row) for row in rows]

    # Automation helpers
    def auto_mark_overdue(self, now_dt: Optional[datetime] = None) -> int:
        """Mark all pending reminders with due_at < now as overdue. Returns count updated."""
        now_iso = self._to_iso(now_dt or datetime.now(timezone.utc))
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                UPDATE reminders
                SET status = ?, notified = 1
                WHERE status = ? AND due_at < ? AND (repeat_interval IS NULL OR repeat_interval = '')
                """,
                (STATUS_OVERDUE, STATUS_PENDING, now_iso),
            )
            return cur.rowcount or 0

    def get_due_for_notification(self, now_dt: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """
        Return pending reminders whose due_at <= now and not yet notified.
        Does not mutate DB.
        """
        now_iso = self._to_iso(now_dt or datetime.now(timezone.utc))
        with self._lock:
            cur = self._conn.execute(
                """
                SELECT * FROM reminders
                WHERE status = ? AND notified = 0 AND due_at <= ?
                ORDER BY due_at ASC, id ASC
                """,
                (STATUS_PENDING, now_iso),
            )
            return [dict(row) for row in cur.fetchall()]

    def mark_notified(self, reminder_ids: List[int]) -> None:
        if not reminder_ids:
            return
        with self._lock, self._conn:
            self._conn.executemany(
                "UPDATE reminders SET notified = 1 WHERE id = ?",
                [(rid,) for rid in reminder_ids],
            )

    def set_due_at(self, reminder_id: int, due_at: datetime, reset_notified: bool = True) -> None:
        due_iso = self._to_iso(due_at)
        with self._lock, self._conn:
            if reset_notified:
                self._conn.execute(
                    "UPDATE reminders SET due_at = ?, notified = 0 WHERE id = ?",
                    (due_iso, reminder_id),
                )
            else:
                self._conn.execute(
                    "UPDATE reminders SET due_at = ? WHERE id = ?",
                    (due_iso, reminder_id),
                )

    def advance_recurring(self, reminders: List[Dict[str, Any]], now_dt: Optional[datetime] = None) -> None:
        if not reminders:
            return
        now_dt = now_dt or datetime.now(timezone.utc)
        with self._lock, self._conn:
            for row in reminders:
                interval = (row.get("repeat_interval") or "").strip().lower()
                if not interval:
                    continue
                due = self.parse_iso(row["due_at"]) if isinstance(row.get("due_at"), str) else now_dt
                step = timedelta(hours=1) if interval == "hour" else timedelta(days=1)
                while due <= now_dt:
                    due += step
                self._conn.execute(
                    "UPDATE reminders SET due_at = ?, notified = 0 WHERE id = ?",
                    (self._to_iso(due), int(row["id"]))
                )

    # Utilities
    @staticmethod
    def _to_iso(dt: datetime) -> str:
        if dt.tzinfo is None:
            # Assume local naive -> convert to UTC preserving wall time by assuming local tz
            # For simplicity, treat naive as local and store as UTC via timestamp
            ts = dt.timestamp()
            return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        return dt.astimezone(timezone.utc).isoformat()

    @staticmethod
    def parse_iso(dt_str: str) -> datetime:
        # sqlite stores exactly what we give; parse as fromisoformat and coerce to aware UTC
        dt = datetime.fromisoformat(dt_str)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)



