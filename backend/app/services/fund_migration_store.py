"""经费迁移/核销的持久化仓库。

与通用模块共用同一个 SQLite 数据库文件（``store.path``），但使用独立的
表承载迁移台账、审核队列、核销回执、财务扣账流水和幂等响应。

写操作统一走 ``BEGIN IMMEDIATE`` 事务；回执对 ``voucher_no`` 建唯一索引、
扣账流水对幂等键建唯一索引，保证并发重复提交也只能产生一张回执、一次扣账。
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterator

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS fm_batches (
        batch_no TEXT PRIMARY KEY,
        stage_no TEXT NOT NULL,
        kind TEXT NOT NULL,
        status TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        summary_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fm_records (
        source_key TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        voucher_no TEXT,
        old_no TEXT,
        stage_no TEXT,
        stage_label TEXT,
        region TEXT,
        title TEXT,
        fund_entry_id INTEGER,
        rehab_id INTEGER,
        raw_amount_text TEXT NOT NULL,
        amount_yuan INTEGER,
        parse_status TEXT NOT NULL,
        issues_json TEXT NOT NULL,
        candidates_json TEXT NOT NULL,
        signoff_json TEXT,
        state TEXT NOT NULL DEFAULT 'migrated',
        receipt_no TEXT,
        review_id INTEGER,
        migrated_batch_no TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_fm_records_voucher_no "
    "ON fm_records(voucher_no) WHERE voucher_no IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_fm_records_stage ON fm_records(stage_no)",
    "CREATE INDEX IF NOT EXISTS ix_fm_records_fund ON fm_records(fund_entry_id)",
    """
    CREATE TABLE IF NOT EXISTS fm_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        review_key TEXT NOT NULL UNIQUE,
        source_key TEXT,
        voucher_no TEXT,
        stage_no TEXT,
        title TEXT,
        raw_text TEXT NOT NULL,
        candidate_yuan INTEGER,
        issues_json TEXT NOT NULL,
        reason TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        resolver TEXT,
        resolved_amount_yuan INTEGER,
        resolved_text TEXT,
        note TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        resolved_at TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_fm_reviews_status ON fm_reviews(status)",
    """
    CREATE TABLE IF NOT EXISTS fm_receipts (
        receipt_no TEXT PRIMARY KEY,
        voucher_no TEXT NOT NULL UNIQUE,
        source_key TEXT,
        stage_no TEXT NOT NULL,
        fund_entry_id INTEGER,
        rehab_id INTEGER,
        amount_yuan INTEGER NOT NULL,
        raw_amount_text TEXT NOT NULL,
        normalized_text TEXT NOT NULL,
        submitter TEXT,
        source_page TEXT,
        idempotency_key TEXT,
        created_at TEXT NOT NULL,
        payload_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fm_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        idem_key TEXT NOT NULL UNIQUE,
        receipt_no TEXT NOT NULL,
        voucher_no TEXT NOT NULL,
        fund_entry_id INTEGER,
        stage_no TEXT NOT NULL,
        amount_yuan INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        balance_after_yuan INTEGER,
        note TEXT,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_fm_ledger_fund ON fm_ledger(fund_entry_id)",
    "CREATE INDEX IF NOT EXISTS ix_fm_ledger_stage ON fm_ledger(stage_no)",
    """
    CREATE TABLE IF NOT EXISTS fm_idem (
        key TEXT PRIMARY KEY,
        response_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fm_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        stage_no TEXT,
        event_type TEXT NOT NULL,
        ref_type TEXT,
        ref_key TEXT,
        amount_yuan INTEGER,
        message TEXT,
        payload_json TEXT,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_fm_events_stage ON fm_events(stage_no)",
]


class MigrationRepository:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            for statement in SCHEMA_STATEMENTS:
                conn.execute(statement)
            conn.commit()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ---- 通用读取 ----
    @staticmethod
    def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return {key: row[key] for key in row.keys()}

    def fetch_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(sql, params).fetchone()
            return self.row_to_dict(row)

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self.row_to_dict(row) for row in rows]

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        with self.transaction() as conn:
            conn.execute(sql, params)

    # ---- 回执序号 ----
    def next_receipt_seq(self, conn: sqlite3.Connection, stage_no: str) -> int:
        like = f"HX-{stage_no.replace('-', '')}-%"
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM fm_receipts WHERE receipt_no LIKE ?",
            (like,),
        ).fetchone()
        return int(row["c"]) + 1

    @staticmethod
    def receipt_no_for(stage_no: str, seq: int) -> str:
        return f"HX-{stage_no.replace('-', '')}-{seq:04d}"


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def loads(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default
