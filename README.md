# Throughline Connector Kit

A small sync engine that treats every vendor API the same way. Each connector answers four questions, and the engine handles the rest.

```python
class Connector(Protocol):
    name: str

    def authenticate(self) -> AuthContext: ...
    def get_sync_order(self) -> Sequence[str]: ...
    def fetch_entities(self, entity_type: str, since: datetime | None) -> Iterable[RawEntity]: ...
    def transform_entity(self, entity_type: str, raw: RawEntity) -> NormalizedRecord: ...
```

It comes from Throughline, a private system I built to pull QuickBooks, Copper, Basecamp, PandaDoc, Acuity and Airtable into one client record. This repo keeps the design and leaves out the vendor code and all company data.

## Why it's split this way

The connector knows the vendor: how to log in, what to fetch, and how to map a record. The engine knows syncing: what order to run in, where the last run stopped, and what to do when a record fails. Adding a vendor means writing one connector. The engine doesn't change.

## Run it

You need Python and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run throughline-example
uv run pytest
```

The example syncs a made-up CRM:

```text
accounts: created=2 updated=0 failed=0 checkpoint=2026-01-03T09:30:00+00:00
contacts: created=2 updated=0 failed=0 checkpoint=2026-01-03T10:00:00+00:00
destination records=4
```

## What happens when something fails

- **One bad record.** `transform_entity` raises `PermanentSyncError`. The engine saves the record in `dead_letters` and keeps going. This matters because once a later record succeeds, the checkpoint moves past the bad one and the next sync won't fetch it again. After fixing the mapping, call `replay_dead_letters()`. A replay never overwrites a newer version, and an error partway through doesn't lose the records still waiting.
- **Anything else, such as a timeout.** The run stops and the checkpoint for that entity stays where it was, so the next run fetches the same records again. Writes are keyed by source, type and ID, so repeating them doesn't create duplicates.

Both cases are covered in [`tests/test_dead_letters.py`](tests/test_dead_letters.py). The engine is one short file: [`engine.py`](src/throughline_connector_kit/engine.py).

## How the private version differs

- It retries timeouts, rate limits and server errors with a delay between tries. This kit doesn't retry.
- It writes to Postgres and stores failed records in a table. This kit keeps everything in memory.
- Its connectors must write three of the four methods. Sync order has a default, and there are optional overrides for things like table names.

## About the code

Built with AI coding agents, with my direction and review. There's more on the design in [this write-up](https://dallascrilley.com/writing/throughline-connectors).

MIT license.
