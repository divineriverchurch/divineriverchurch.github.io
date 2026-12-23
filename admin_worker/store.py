from __future__ import annotations

import copy
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Mapping

from .app import ConflictError, Identity, NotFoundError


class SQLiteStore:
    """Small durable store for private drafts and cleanup requests."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = ":memory:" if not path else str(Path(path))
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._connection = sqlite3.connect(self.path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS drafts (
                id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                created_by TEXT NOT NULL,
                status TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1,
                idempotency_key TEXT UNIQUE,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS gallery_prs (
                request_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cleanups (
                id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                requested_by TEXT NOT NULL,
                status TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1
            );
            """
        )
        self._connection.commit()

    def _write(self, sql: str, params: tuple[Any, ...]) -> sqlite3.Cursor:
        with self._lock:
            cursor = self._connection.execute(sql, params)
            self._connection.commit()
            return cursor


class DraftStore(SQLiteStore):
    def create(self, draft: Mapping[str, Any]) -> dict[str, Any]:
        item = copy.deepcopy(dict(draft))
        item.setdefault("revision", 1)
        key = item.get("idempotency_key")
        with self._lock:
            if key:
                row = self._connection.execute(
                    "SELECT payload FROM drafts WHERE idempotency_key = ?", (key,)
                ).fetchone()
                if row:
                    return json.loads(row["payload"])
            try:
                self._connection.execute(
                    "INSERT INTO drafts (id, payload, created_by, status, revision, idempotency_key, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(item["id"]),
                        json.dumps(item),
                        str(item.get("created_by", "")),
                        str(item.get("status", "draft")),
                        int(item.get("revision", 1)),
                        key,
                        item.get("updated_at"),
                    ),
                )
                self._connection.commit()
            except sqlite3.IntegrityError as exc:
                raise ConflictError("A draft with this identifier already exists.") from exc
        return copy.deepcopy(item)

    def get(self, draft_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload FROM drafts WHERE id = ?", (draft_id,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def find_by_idempotency(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload FROM drafts WHERE idempotency_key = ?", (key,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def update(
        self,
        draft_id: str,
        changes: Mapping[str, Any],
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload, revision FROM drafts WHERE id = ?", (draft_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError("Draft not found.")
            current = json.loads(row["payload"])
            revision = int(row["revision"])
            if expected_revision is not None and revision != expected_revision:
                raise ConflictError("The draft changed since it was loaded; reload and retry.")
            current.update(copy.deepcopy(dict(changes)))
            revision += 1
            current["revision"] = revision
            self._connection.execute(
                "UPDATE drafts SET payload = ?, status = ?, revision = ?, updated_at = ? WHERE id = ? AND revision = ?",
                (
                    json.dumps(current),
                    str(current.get("status", "draft")),
                    revision,
                    current.get("updated_at"),
                    draft_id,
                    row["revision"],
                ),
            )
            self._connection.commit()
        return copy.deepcopy(current)

    def attach_pr(self, draft_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload FROM drafts WHERE id = ?", (draft_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError("Draft not found.")
            current = json.loads(row["payload"])
            current.update(copy.deepcopy(dict(values)))
            self._connection.execute(
                "UPDATE drafts SET payload = ? WHERE id = ?",
                (json.dumps(current), draft_id),
            )
            self._connection.commit()
        return copy.deepcopy(current)

    def list_for(self, identity: Identity) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute("SELECT payload FROM drafts").fetchall()
        drafts = [json.loads(row["payload"]) for row in rows]
        if identity.role not in {"content_approver", "administrator"}:
            drafts = [item for item in drafts if item.get("created_by") == identity.email]
        return sorted(drafts, key=lambda item: (item.get("created_at", ""), item.get("id", "")))

    def count(self) -> int:
        with self._lock:
            return int(self._connection.execute("SELECT COUNT(*) FROM drafts").fetchone()[0])


class CleanupStore(SQLiteStore):
    def create(self, request: Mapping[str, Any]) -> dict[str, Any]:
        item = copy.deepcopy(dict(request))
        item.setdefault("revision", 1)
        with self._lock:
            try:
                self._connection.execute(
                    "INSERT INTO cleanups (id, payload, requested_by, status, revision) VALUES (?, ?, ?, ?, ?)",
                    (
                        str(item["id"]),
                        json.dumps(item),
                        str(item.get("requested_by", "")),
                        str(item.get("status", "pending_approval")),
                        int(item.get("revision", 1)),
                    ),
                )
                self._connection.commit()
            except sqlite3.IntegrityError as exc:
                raise ConflictError("A cleanup request with this identifier already exists.") from exc
        return copy.deepcopy(item)

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload FROM cleanups WHERE id = ?", (request_id,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def update(
        self,
        request_id: str,
        changes: Mapping[str, Any],
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload, revision FROM cleanups WHERE id = ?", (request_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError("Cleanup request not found.")
            current = json.loads(row["payload"])
            if expected_revision is not None and int(row["revision"]) != expected_revision:
                raise ConflictError("The cleanup request changed since it was loaded.")
            current.update(copy.deepcopy(dict(changes)))
            revision = int(row["revision"]) + 1
            current["revision"] = revision
            self._connection.execute(
                "UPDATE cleanups SET payload = ?, status = ?, revision = ? WHERE id = ? AND revision = ?",
                (json.dumps(current), str(current.get("status")), revision, request_id, row["revision"]),
            )
            self._connection.commit()
        return copy.deepcopy(current)


class GalleryPRStore(SQLiteStore):
    def save(self, request_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        item = copy.deepcopy(dict(payload))
        with self._lock:
            self._connection.execute(
                "INSERT INTO gallery_prs (request_id, payload) VALUES (?, ?) "
                "ON CONFLICT(request_id) DO UPDATE SET payload = excluded.payload",
                (request_id, json.dumps(item)),
            )
            self._connection.commit()
        return copy.deepcopy(item)

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload FROM gallery_prs WHERE request_id = ?",
                (request_id,),
            ).fetchone()
        return json.loads(row["payload"]) if row else None
