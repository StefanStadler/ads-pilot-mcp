# Copyright (C) 2026 Tobias Leingruber
# SPDX-License-Identifier: AGPL-3.0-only
"""Change log storage, scoped to a tenant.

Every executed write is recorded as one entry (a JSON-serializable dict with at least change_id,
time, profile, customer_id, tool, object, field, old and new). The Writer builds the entries; a
ChangeLog only stores and finds them.

Contract for every implementation (the local file below, later a database):

- Append-only. Entries are never changed or deleted. A revert is a new entry that points to the
  old one (reverted_change_id), it does not edit it.
- Every method takes a tenant_id, and a tenant only ever sees its own entries. An entry of another
  tenant behaves exactly as if it did not exist: recent() leaves it out, get() returns None. Callers
  rely on this to answer "not found" without revealing that the change_id exists elsewhere.
- append() stores tenant_id on each entry (field "tenant_id"), overriding whatever the entry says.
- recent() returns the newest entries first.
- change_ids are unique per tenant (the Writer uses random IDs, so in practice globally).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Protocol

from .config import DEFAULT_TENANT


class ChangeLog(Protocol):
    def append(self, tenant_id: str, entries: list[dict[str, Any]]) -> None:
        """Store these entries for tenant_id, in this order. Never overwrite or remove existing ones."""
        ...

    def recent(self, tenant_id: str, limit: int) -> list[dict[str, Any]]:
        """Up to limit entries of tenant_id, newest first."""
        ...

    def get(self, tenant_id: str, change_id: str) -> dict[str, Any] | None:
        """The entry with this change_id if it belongs to tenant_id, else None."""
        ...


class FileChangeLog:
    """The default: one JSON line per entry in a local file (logs/changes.jsonl).

    Lines written before tenants existed have no tenant_id and belong to the default tenant.
    """

    def __init__(self, path: Path):
        self.path = path

    def append(self, tenant_id: str, entries: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            for entry in entries:
                f.write(json.dumps({**entry, "tenant_id": tenant_id}, ensure_ascii=False) + "\n")

    def recent(self, tenant_id: str, limit: int) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        return list(reversed(self._entries(tenant_id)))[:limit]

    def get(self, tenant_id: str, change_id: str) -> dict[str, Any] | None:
        for entry in self._entries(tenant_id, contains=f'"{change_id}"'):
            if entry.get("change_id") == change_id:
                return entry
        return None

    def _entries(self, tenant_id: str, contains: str | None = None) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or (contains and contains not in line):
                continue
            entry = json.loads(line)
            if entry.get("tenant_id", DEFAULT_TENANT) == tenant_id:
                out.append(entry)
        return out
