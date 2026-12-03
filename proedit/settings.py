"""SQLite-backed persistent settings and metadata store."""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any

from .paths import app_data_dir


class Settings:
    _instance: "Settings | None" = None

    def __init__(self, path=None):
        self._path = str(path or (app_data_dir() / "settings.db"))
        self._lock = threading.Lock()
        self._con = sqlite3.connect(self._path, check_same_thread=False)
        self._con.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")
        self._con.execute(
            "CREATE TABLE IF NOT EXISTS recent (path TEXT PRIMARY KEY, opened REAL)")
        self._con.execute(
            "CREATE TABLE IF NOT EXISTS media_meta (path TEXT PRIMARY KEY, mtime REAL, info TEXT)")
        self._con.commit()

    @classmethod
    def get(cls) -> "Settings":
        if cls._instance is None:
            cls._instance = Settings()
        return cls._instance

    # ---- key/value -----------------------------------------------------
    def value(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row[0])
        except Exception:
            return default

    def set_value(self, key: str, value: Any) -> None:
        with self._lock:
            self._con.execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)",
                              (key, json.dumps(value)))
            self._con.commit()

    # ---- recent projects ----------------------------------------------
    def add_recent(self, path: str) -> None:
        import time
        with self._lock:
            self._con.execute("INSERT OR REPLACE INTO recent VALUES (?, ?)", (path, time.time()))
            self._con.commit()

    def recent(self, limit: int = 10) -> list[str]:
        with self._lock:
            rows = self._con.execute(
                "SELECT path FROM recent ORDER BY opened DESC LIMIT ?", (limit,)).fetchall()
        return [r[0] for r in rows]

    # ---- cached media probe results -----------------------------------
    def media_info(self, path: str, mtime: float):
        with self._lock:
            row = self._con.execute("SELECT mtime, info FROM media_meta WHERE path=?",
                                    (path,)).fetchone()
        if row and abs(row[0] - mtime) < 1e-6:
            return json.loads(row[1])
        return None

    def set_media_info(self, path: str, mtime: float, info: dict) -> None:
        with self._lock:
            self._con.execute("INSERT OR REPLACE INTO media_meta VALUES (?, ?, ?)",
                              (path, mtime, json.dumps(info)))
            self._con.commit()
