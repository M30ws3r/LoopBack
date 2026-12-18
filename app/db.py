"""SQLite 저장소. 모든 쿼리는 '?' 자리표시자(파라미터화된 쿼리)만 쓴다.
문자열 연결/포매팅으로 SQL 을 만들지 않는다 → SQL Injection 차단.
개인정보·작업일지·도안 본문은 crypto 모듈로 암호화한 값만 저장한다."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  email_bidx TEXT NOT NULL UNIQUE,
  email_ct TEXT NOT NULL,
  name_ct TEXT NOT NULL,
  pw_hash TEXT NOT NULL,
  dek_wrapped TEXT NOT NULL,
  kek_id TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  csrf TEXT NOT NULL,
  expires_at INTEGER NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title_ct TEXT NOT NULL,
  pattern_ct TEXT NOT NULL,
  worklog_ct TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_projects_user ON projects(user_id);
CREATE TABLE IF NOT EXISTS analyses (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  revision_hash TEXT NOT NULL,
  decision TEXT NOT NULL,
  revision_ct TEXT NOT NULL,
  report_ct TEXT NOT NULL,
  acknowledged INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_analyses_project ON analyses(project_id);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  user_id TEXT,
  event TEXT NOT NULL,
  ip_fp TEXT
);
"""


class DB:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            if str(path) != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def all(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def audit(self, event: str, user_id: str | None = None, ip_fp: str | None = None) -> None:
        # 감사 로그에는 이메일·비밀번호·토큰 같은 민감값을 남기지 않는다
        self.execute("INSERT INTO audit_log (ts, user_id, event, ip_fp) VALUES (?, ?, ?, ?)",
                     (int(time.time()), user_id, event, ip_fp))
