from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable

from .contract import Connector, NormalizedRecord, RawEntity, SyncResult


class PermanentSyncError(Exception):
    """Raised when a record cannot be retried safely without source changes."""


@dataclass
class InMemoryDestination:
    """Small destination adapter used by tests and the synthetic example."""

    records: dict[tuple[str, str, str], NormalizedRecord] = field(default_factory=dict)

    def upsert(self, record: NormalizedRecord) -> str:
        operation = "updated" if record.key in self.records else "created"
        self.records[record.key] = record
        return operation


@dataclass(frozen=True)
class DeadLetter:
    """A record that failed permanently, kept so it can be fixed and replayed."""

    source_system: str
    entity_type: str
    raw: RawEntity
    error: str


@dataclass
class SyncEngine:
    """Generic sync loop that keeps connector-specific logic out of the engine."""

    connector: Connector
    destination: InMemoryDestination
    checkpoints: dict[tuple[str, str], datetime] = field(default_factory=dict)
    dead_letters: list[DeadLetter] = field(default_factory=list)

    def sync(self, entity_types: Iterable[str] | None = None, incremental: bool = True) -> dict[str, SyncResult]:
        self.connector.authenticate()
        ordered_entities = list(entity_types or self.connector.get_sync_order())
        results: dict[str, SyncResult] = {}

        for entity_type in ordered_entities:
            since = self.checkpoints.get((self.connector.name, entity_type)) if incremental else None
            result = SyncResult(entity_type=entity_type)

            for raw in self.connector.fetch_entities(entity_type, since):
                try:
                    record = self.connector.transform_entity(entity_type, raw)
                    operation = self.destination.upsert(record)
                    if operation == "created":
                        result.created += 1
                    else:
                        result.updated += 1

                    if result.checkpoint is None or record.updated_at > result.checkpoint:
                        result.checkpoint = record.updated_at
                except PermanentSyncError as exc:
                    result.failed += 1
                    result.errors.append(str(exc))
                    # The checkpoint moves past this record, so the next
                    # incremental fetch will not return it. Keep it here.
                    self.dead_letters.append(DeadLetter(self.connector.name, entity_type, raw, str(exc)))

            if result.checkpoint is not None:
                self.checkpoints[(self.connector.name, entity_type)] = result.checkpoint

            results[entity_type] = result

        return results

    def replay_dead_letters(self) -> int:
        """Retry every dead letter. Return how many were written."""
        pending, self.dead_letters = self.dead_letters, []
        written = 0
        for letter in pending:
            try:
                record = self.connector.transform_entity(letter.entity_type, letter.raw)
            except PermanentSyncError as exc:
                self.dead_letters.append(DeadLetter(letter.source_system, letter.entity_type, letter.raw, str(exc)))
                continue
            current = self.destination.records.get(record.key)
            if current is None or current.updated_at <= record.updated_at:
                self.destination.upsert(record)
                written += 1
        return written
