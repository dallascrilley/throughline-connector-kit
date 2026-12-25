from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Sequence

import pytest

from throughline_connector_kit.contract import AuthContext, NormalizedRecord, RawEntity
from throughline_connector_kit.engine import InMemoryDestination, PermanentSyncError, SyncEngine


def day(number: int) -> datetime:
    return datetime(2026, 1, number, tzinfo=timezone.utc)


class FlakyConnector:
    """Three records, where the middle one fails until the mapping is fixed."""

    name = "flaky"

    def __init__(self, error: Exception) -> None:
        self.error: Exception | None = error
        self.rows: list[RawEntity] = [
            {"id": "a", "updated_at": day(1)},
            {"id": "bad", "updated_at": day(2)},
            {"id": "c", "updated_at": day(3)},
        ]

    def authenticate(self) -> AuthContext:
        return AuthContext(principal="test")

    def get_sync_order(self) -> Sequence[str]:
        return ["accounts"]

    def fetch_entities(self, entity_type: str, since: datetime | None) -> Iterable[RawEntity]:
        return [row for row in self.rows if since is None or row["updated_at"] > since]

    def transform_entity(self, entity_type: str, raw: RawEntity) -> NormalizedRecord:
        if raw["id"] == "bad" and self.error is not None:
            raise self.error
        return NormalizedRecord(self.name, entity_type, raw["id"], raw["updated_at"], dict(raw))


def test_failed_record_is_kept_when_the_checkpoint_moves_past_it() -> None:
    connector = FlakyConnector(PermanentSyncError("unmapped stage"))
    engine = SyncEngine(connector, InMemoryDestination())

    result = engine.sync()["accounts"]

    assert (result.created, result.failed) == (2, 1)
    assert [letter.raw["id"] for letter in engine.dead_letters] == ["bad"]

    connector.error = None
    assert engine.sync()["accounts"].created == 0
    assert engine.replay_dead_letters() == 1
    assert ("flaky", "accounts", "bad") in engine.destination.records
    assert engine.dead_letters == []


def test_replay_keeps_a_record_that_still_fails() -> None:
    engine = SyncEngine(FlakyConnector(PermanentSyncError("unmapped stage")), InMemoryDestination())
    engine.sync()

    assert engine.replay_dead_letters() == 0
    assert len(engine.dead_letters) == 1


def test_replay_does_not_overwrite_a_newer_version() -> None:
    connector = FlakyConnector(PermanentSyncError("unmapped stage"))
    engine = SyncEngine(connector, InMemoryDestination())
    engine.sync()
    connector.error = None
    connector.rows.append({"id": "bad", "updated_at": day(4)})
    engine.sync()

    assert engine.replay_dead_letters() == 0
    assert engine.destination.records[("flaky", "accounts", "bad")].updated_at == day(4)


def test_unexpected_error_stops_the_run_without_moving_the_checkpoint() -> None:
    engine = SyncEngine(FlakyConnector(TimeoutError("source timed out")), InMemoryDestination())

    with pytest.raises(TimeoutError):
        engine.sync()

    assert engine.checkpoints == {}


def test_unexpected_error_during_replay_keeps_every_letter() -> None:
    connector = FlakyConnector(PermanentSyncError("unmapped stage"))
    engine = SyncEngine(connector, InMemoryDestination())
    engine.sync()
    connector.error = TimeoutError("source timed out")

    with pytest.raises(TimeoutError):
        engine.replay_dead_letters()

    assert [letter.raw["id"] for letter in engine.dead_letters] == ["bad"]


def test_fetching_the_same_failure_again_keeps_one_letter() -> None:
    engine = SyncEngine(FlakyConnector(PermanentSyncError("unmapped stage")), InMemoryDestination())

    engine.sync()
    engine.sync(incremental=False)

    assert len(engine.dead_letters) == 1
