from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .app import ConflictError, Identity, NotFoundError
from .idempotency import (
    DEFAULT_OPERATION,
    idempotency_payload_hash,
    normalize_actor_identity,
    normalize_operation,
    normalize_request_id,
    valid_payload_hash,
)

DRAFT_SCOPE_COLUMNS = ("actor_identity", "operation", "request_id")
_IDEMPOTENCY_CONFLICT = "request_id was already used with a different payload"
_DRAFTS_TABLE_BODY = """
(
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    created_by TEXT NOT NULL,
    status TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    actor_identity TEXT NOT NULL DEFAULT '',
    operation TEXT NOT NULL DEFAULT 'submit_draft',
    request_id TEXT,
    idempotency_payload_hash TEXT,
    updated_at TEXT
)
"""


class SQLiteStore:
    """Small durable store for private drafts and cleanup requests."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = ":memory:" if not path else str(Path(path))
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.backup_path: Path | None = None
        self.migrated = False
        self._connection = sqlite3.connect(
            self.path,
            check_same_thread=False,
            timeout=30.0,
            isolation_level=None,
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA busy_timeout=30000")
        self._connection.execute("PRAGMA foreign_keys=ON")
        try:
            self._connection.execute("BEGIN IMMEDIATE")
            state = self._drafts_schema_state()
            if state in {"legacy", "incomplete"}:
                if self.path != ":memory:":
                    self.backup_path = self._backup_database()
                    print(
                        "SQLite pre-scoped-idempotency backup created: "
                        f"{self.backup_path}",
                        flush=True,
                    )
                self._rebuild_drafts()
                self.migrated = True
            else:
                self._create_schema()
            check = self._connection.execute("PRAGMA integrity_check").fetchall()
            if len(check) != 1 or check[0][0] != "ok":
                raise RuntimeError("SQLite integrity check failed after store initialization.")
            self._connection.execute("COMMIT")
        except BaseException:
            self._rollback()
            raise
        if self.path != ":memory:":
            self._connection.execute("PRAGMA journal_mode=WAL")

    def _rollback(self) -> None:
        if self._connection.in_transaction:
            self._connection.execute("ROLLBACK")

    def _drafts_schema_state(self) -> str:
        table = self._connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'drafts'"
        ).fetchone()
        if table is None:
            return "none"
        columns = {
            row["name"]
            for row in self._connection.execute("PRAGMA table_info(drafts)").fetchall()
        }
        required = {"actor_identity", "operation", "request_id", "idempotency_payload_hash"}
        if not required.issubset(columns) or "idempotency_key" in columns:
            return "legacy"
        if not self._has_scoped_unique_index():
            return "incomplete"
        return "current"

    def _has_scoped_unique_index(self) -> bool:
        indexes = self._connection.execute("PRAGMA index_list(drafts)").fetchall()
        for index in indexes:
            if not index["unique"]:
                continue
            name = str(index["name"]).replace('"', '""')
            columns = tuple(
                row["name"]
                for row in self._connection.execute(
                    f'PRAGMA index_info("{name}")'
                ).fetchall()
            )
            if columns == DRAFT_SCOPE_COLUMNS:
                return True
        return False

    def _create_draft_indexes(self) -> None:
        self._connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_drafts_idempotency_scope "
            "ON drafts(actor_identity, operation, request_id)"
        )
        self._connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_drafts_created_by ON drafts(created_by)"
        )

    def _create_support_tables(self) -> None:
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS gallery_prs (
                request_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL
            )
            """
        )
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS cleanups (
                id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                requested_by TEXT NOT NULL,
                status TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1
            )
            """
        )

    def _create_schema(self) -> None:
        self._connection.execute(
            f"CREATE TABLE IF NOT EXISTS drafts {_DRAFTS_TABLE_BODY}"
        )
        self._create_draft_indexes()
        self._create_support_tables()

    @staticmethod
    def _table_counts(connection: sqlite3.Connection) -> dict[str, int]:
        names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        counts: dict[str, int] = {}
        for name in names:
            quoted = str(name).replace('"', '""')
            counts[str(name)] = int(
                connection.execute(f'SELECT COUNT(*) FROM "{quoted}"').fetchone()[0]
            )
        return counts

    def _backup_database(self) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        base = f"{self.path}.pre-scoped-idempotency.{timestamp}"
        counter = 0
        candidate: Path | None = None
        while candidate is None:
            suffix = ".bak" if counter == 0 else f"-{counter}.bak"
            possible = Path(f"{base}{suffix}")
            try:
                descriptor = os.open(
                    possible,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                    0o600,
                )
            except FileExistsError:
                counter += 1
                continue
            os.close(descriptor)
            candidate = possible
        source = sqlite3.connect(self.path, timeout=30.0)
        target = sqlite3.connect(str(candidate), timeout=30.0)
        try:
            source.backup(target)
            check = target.execute("PRAGMA integrity_check").fetchall()
            if len(check) != 1 or check[0][0] != "ok":
                raise RuntimeError("SQLite pre-migration backup failed integrity check.")
            source_counts = self._table_counts(source)
            target_counts = self._table_counts(target)
            if source_counts != target_counts:
                raise RuntimeError("SQLite pre-migration backup row counts do not match.")
        except BaseException:
            target.close()
            source.close()
            try:
                candidate.unlink()
            except OSError:
                pass
            raise
        target.close()
        source.close()
        return candidate

    def _rebuild_drafts(self) -> None:
        columns = {
            row["name"]
            for row in self._connection.execute("PRAGMA table_info(drafts)").fetchall()
        }
        if "payload" not in columns:
            raise RuntimeError("Legacy drafts table has no payload column.")
        rows = self._connection.execute("SELECT * FROM drafts").fetchall()
        self._connection.execute("DROP TABLE IF EXISTS drafts_scoped_new")
        self._connection.execute(
            f"CREATE TABLE drafts_scoped_new {_DRAFTS_TABLE_BODY}"
        )
        for row in rows:
            mapping = {key: row[key] for key in row.keys()}
            raw_payload = mapping.get("payload")
            try:
                payload = json.loads(str(raw_payload))
            except (TypeError, json.JSONDecodeError):
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            actor_identity = normalize_actor_identity(
                mapping.get("created_by") or payload.get("created_by")
            )
            operation = normalize_operation(
                mapping.get("operation") or payload.get("operation"),
                default=DEFAULT_OPERATION,
            )
            request_id = (
                normalize_request_id(mapping.get("request_id"))
                or normalize_request_id(mapping.get("idempotency_key"))
                or normalize_request_id(payload.get("request_id"))
                or normalize_request_id(payload.get("idempotency_key"))
            )
            payload_hash = idempotency_payload_hash(payload)
            revision = int(
                mapping.get("revision")
                if mapping.get("revision") is not None
                else payload.get("revision", 1)
            )
            status = str(
                mapping.get("status")
                or payload.get("status")
                or "draft"
            )
            updated_at = (
                mapping.get("updated_at")
                if "updated_at" in mapping
                else payload.get("updated_at")
            )
            self._connection.execute(
                """
                INSERT INTO drafts_scoped_new (
                    id, payload, created_by, status, revision,
                    actor_identity, operation, request_id,
                    idempotency_payload_hash, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(mapping.get("id")),
                    str(raw_payload),
                    str(mapping.get("created_by") or payload.get("created_by") or ""),
                    status,
                    revision,
                    actor_identity,
                    operation,
                    request_id,
                    payload_hash,
                    updated_at,
                ),
            )
        self._connection.execute("DROP TABLE drafts")
        self._connection.execute(
            "ALTER TABLE drafts_scoped_new RENAME TO drafts"
        )
        self._create_draft_indexes()
        self._create_support_tables()

    def _write(self, sql: str, params: tuple[Any, ...]) -> sqlite3.Cursor:
        with self._lock:
            cursor = self._connection.execute(sql, params)
            self._connection.commit()
            return cursor


class DraftStore(SQLiteStore):
    @staticmethod
    def _hydrate_row(row: sqlite3.Row) -> dict[str, Any]:
        item = json.loads(row["payload"])
        keys = set(row.keys())
        for name in ("actor_identity", "operation", "idempotency_payload_hash"):
            if name in keys and row[name] is not None and name not in item:
                item[name] = row[name]
        if "request_id" in keys and row["request_id"] is not None:
            item.setdefault("request_id", row["request_id"])
        return item

    @staticmethod
    def _prepare_draft(
        draft: Mapping[str, Any],
    ) -> tuple[dict[str, Any], tuple[Any, ...]]:
        item = copy.deepcopy(dict(draft))
        item.setdefault("revision", 1)
        request_id = normalize_request_id(
            item.get("request_id") or item.get("idempotency_key")
        )
        actor_identity = normalize_actor_identity(
            item.get("actor_identity") or item.get("created_by")
        )
        operation = normalize_operation(
            item.get("operation"),
            default=DEFAULT_OPERATION,
        )
        payload_hash = idempotency_payload_hash(item)
        item["actor_identity"] = actor_identity
        item["operation"] = operation
        if request_id is not None:
            item["request_id"] = request_id
        item["idempotency_payload_hash"] = payload_hash
        metadata = (
            str(item["id"]),
            json.dumps(item),
            str(item.get("created_by", "")),
            str(item.get("status", "draft")),
            int(item.get("revision", 1)),
            actor_identity,
            operation,
            request_id,
            payload_hash,
            item.get("updated_at"),
        )
        return item, metadata

    @staticmethod
    def _verify_same_payload(existing: Mapping[str, Any], expected_hash: str) -> None:
        stored_hash = valid_payload_hash(existing.get("idempotency_payload_hash"))
        if stored_hash is None:
            stored_hash = idempotency_payload_hash(existing)
        if stored_hash != expected_hash:
            raise ConflictError(_IDEMPOTENCY_CONFLICT)

    def _find_idempotency_unlocked(
        self,
        actor_identity: str,
        operation: str,
        request_id: str,
    ) -> dict[str, Any] | None:
        row = self._connection.execute(
            """
            SELECT * FROM drafts
            WHERE actor_identity = ? AND operation = ? AND request_id = ?
            """,
            (actor_identity, operation, request_id),
        ).fetchone()
        return self._hydrate_row(row) if row is not None else None

    def _insert_draft(
        self,
        metadata: tuple[str, str, str, str, int, str, str, str | None, str, Any],
    ) -> None:
        self._connection.execute(
            """
            INSERT INTO drafts (
                id, payload, created_by, status, revision,
                actor_identity, operation, request_id,
                idempotency_payload_hash, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            metadata,
        )

    def create_idempotent(
        self,
        draft: Mapping[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        item, metadata = self._prepare_draft(draft)
        (
            _draft_id,
            _payload,
            _created_by,
            _status,
            _revision,
            actor_identity,
            operation,
            request_id,
            payload_hash,
            _updated_at,
        ) = metadata
        with self._lock:
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                if request_id:
                    existing = self._find_idempotency_unlocked(
                        actor_identity,
                        operation,
                        request_id,
                    )
                    if existing is not None:
                        self._rollback()
                        self._verify_same_payload(existing, payload_hash)
                        return copy.deepcopy(existing), False
                self._insert_draft(metadata)
                self._connection.execute("COMMIT")
                return copy.deepcopy(item), True
            except sqlite3.IntegrityError as exc:
                self._rollback()
                if request_id:
                    existing = self._find_idempotency_unlocked(
                        actor_identity,
                        operation,
                        request_id,
                    )
                    if existing is not None:
                        self._verify_same_payload(existing, payload_hash)
                        return copy.deepcopy(existing), False
                raise ConflictError(
                    "A draft with this identifier already exists."
                ) from exc
            except BaseException:
                self._rollback()
                raise

    def create(self, draft: Mapping[str, Any]) -> dict[str, Any]:
        stored, _created = self.create_idempotent(draft)
        return stored

    def get(self, draft_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM drafts WHERE id = ?", (draft_id,)
            ).fetchone()
        return self._hydrate_row(row) if row else None

    def find_by_idempotency(
        self,
        actor_identity: str,
        operation: str,
        request_id: str,
    ) -> dict[str, Any] | None:
        actor = normalize_actor_identity(actor_identity)
        op = normalize_operation(operation)
        req = normalize_request_id(request_id)
        if not actor or req is None:
            return None
        with self._lock:
            return self._find_idempotency_unlocked(actor, op, req)

    def update(
        self,
        draft_id: str,
        changes: Mapping[str, Any],
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM drafts WHERE id = ?", (draft_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError("Draft not found.")
            current = self._hydrate_row(row)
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
                "SELECT * FROM drafts WHERE id = ?", (draft_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError("Draft not found.")
            current = self._hydrate_row(row)
            current.update(copy.deepcopy(dict(values)))
            self._connection.execute(
                "UPDATE drafts SET payload = ? WHERE id = ?",
                (json.dumps(current), draft_id),
            )
            self._connection.commit()
        return copy.deepcopy(current)

    def list_for(self, identity: Identity) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute("SELECT * FROM drafts").fetchall()
        drafts = [self._hydrate_row(row) for row in rows]
        if identity.role not in {"content_approver", "administrator"}:
            actor = normalize_actor_identity(identity.email)
            drafts = [
                item
                for item in drafts
                if normalize_actor_identity(item.get("created_by")) == actor
            ]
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
    @staticmethod
    def _normalize(payload: Mapping[str, Any]) -> dict[str, Any]:
        item = copy.deepcopy(dict(payload))
        publication_status = item.get("publication_status") or item.get("status") or "staged"
        item["publication_status"] = str(publication_status)
        if "status" not in item:
            item["status"] = item["publication_status"]
        return item

    def save(self, request_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        item = self._normalize(payload)
        item["request_id"] = request_id
        with self._lock:
            self._connection.execute(
                "INSERT INTO gallery_prs (request_id, payload) VALUES (?, ?) "
                "ON CONFLICT(request_id) DO UPDATE SET payload = excluded.payload",
                (request_id, json.dumps(item)),
            )
            self._connection.commit()
        return copy.deepcopy(item)

    def update(self, request_id: str, changes: Mapping[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload FROM gallery_prs WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if row is None:
                return None
            current = self._normalize(json.loads(row["payload"]))
            current.update(copy.deepcopy(dict(changes)))
            current["request_id"] = request_id
            item = self._normalize(current)
            self._connection.execute(
                "UPDATE gallery_prs SET payload = ? WHERE request_id = ?",
                (json.dumps(item), request_id),
            )
            self._connection.commit()
        return copy.deepcopy(item)

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload FROM gallery_prs WHERE request_id = ?",
                (request_id,),
            ).fetchone()
        return self._normalize(json.loads(row["payload"])) if row else None

    def list_all(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT payload FROM gallery_prs ORDER BY request_id"
            ).fetchall()
        return [self._normalize(json.loads(row["payload"])) for row in rows]

    def list_for_event(self, event_id: str) -> list[dict[str, Any]]:
        return [
            item
            for item in self.list_all()
            if str(item.get("event_id") or "") == str(event_id)
        ]
