from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping


def utc_timestamp(clock: Callable[[], datetime] | None = None) -> str:
    value = (clock or (lambda: datetime.now(timezone.utc)))()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _canonical(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


@dataclass(frozen=True)
class AuditEntry:
    sequence: int
    actor: str
    role: str
    utc_timestamp: str
    source_revision: str
    action: str
    target: str
    commit_sha: str | None
    metadata: Mapping[str, Any]
    previous_hash: str
    entry_hash: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "actor": self.actor,
            "role": self.role,
            "utc_timestamp": self.utc_timestamp,
            "source_revision": self.source_revision,
            "action": self.action,
            "target": self.target,
            "commit_sha": self.commit_sha,
            "metadata": copy.deepcopy(dict(self.metadata)),
            "previous_hash": self.previous_hash,
            "entry_hash": self.entry_hash,
        }


class AuditLog:
    def __init__(
        self,
        path: str | Path | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.path = Path(path) if path else None
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._entries: list[AuditEntry] = []
        self._last_hash = "0" * 64
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists():
                self._load()

    def _load(self) -> None:
        assert self.path is not None
        for raw_line in self.path.read_text(encoding="utf-8").splitlines():
            if not raw_line.strip():
                continue
            payload = json.loads(raw_line)
            entry = AuditEntry(
                sequence=int(payload["sequence"]),
                actor=str(payload["actor"]),
                role=str(payload["role"]),
                utc_timestamp=str(payload["utc_timestamp"]),
                source_revision=str(payload["source_revision"]),
                action=str(payload["action"]),
                target=str(payload["target"]),
                commit_sha=payload.get("commit_sha"),
                metadata=dict(payload.get("metadata", {})),
                previous_hash=str(payload["previous_hash"]),
                entry_hash=str(payload["entry_hash"]),
            )
            self._entries.append(entry)
            self._last_hash = entry.entry_hash

    def append(
        self,
        *,
        actor: str,
        role: str,
        source_revision: str,
        action: str,
        target: str,
        commit_sha: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> AuditEntry:
        with self._lock:
            sequence = len(self._entries) + 1
            body = {
                "sequence": sequence,
                "actor": actor,
                "role": role,
                "utc_timestamp": utc_timestamp(self.clock),
                "source_revision": source_revision,
                "action": action,
                "target": target,
                "commit_sha": commit_sha,
                "metadata": dict(metadata or {}),
                "previous_hash": self._last_hash,
            }
            entry_hash = hashlib.sha256(_canonical(body)).hexdigest()
            entry = AuditEntry(entry_hash=entry_hash, **body)
            if self.path:
                descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                try:
                    os.chmod(self.path, 0o600)
                    os.write(descriptor, _canonical(entry.as_dict()) + b"\n")
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            self._entries.append(entry)
            self._last_hash = entry_hash
            return entry

    @property
    def entries(self) -> tuple[AuditEntry, ...]:
        with self._lock:
            return tuple(self._entries)

    def verify(self) -> bool:
        previous = "0" * 64
        for index, entry in enumerate(self.entries, start=1):
            if entry.sequence != index:
                return False
            payload = entry.as_dict()
            entry_hash = payload.pop("entry_hash")
            if entry.previous_hash != previous:
                return False
            if hashlib.sha256(_canonical(payload)).hexdigest() != entry_hash:
                return False
            previous = entry_hash
        return True
