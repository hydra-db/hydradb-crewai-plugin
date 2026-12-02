<p align="center">
  <img src="https://raw.githubusercontent.com/hydra-db/hydradb-crewai-plugin/main/assets/icon.png" width="96" alt="HydraDB" />
</p>

# crewai-hydradb

HydraDB as external memory for [CrewAI](https://crewai.com) agents. Your crews
recall relevant history on each task and persist their outputs into
[HydraDB](https://hydradb.com), so memory survives across runs.

## Install

```bash
pip install crewai-hydradb   # once published; for local dev: pip install -e .
```

Install Node.js 22 or later, then install the pinned TypeScript SDK once per user.
The three Python integrations can share this SDK install:

```bash
npm install --prefix "$HOME/.hydradb/python-plugins" --save-exact @hydradb/sdk@2.1.8
```

Version 2.1.8 keeps support for the split-layout `app_knowledge` ingest field.
The Python client uses Node to run the SDK; it does not download dependencies at runtime.

## Prerequisites

This plugin uses CrewAI's `ExternalMemory` interface. Install CrewAI 1.0–1.9
with the `crewai-hydradb[crewai]` extra; CrewAI 1.10 removed that interface.

- Python >= 3.10
- A HydraDB account: API key + tenant ID ([hydradb.com](https://hydradb.com))
- `crewai >= 1.0, < 1.11`

## CrewAI version compatibility

This integration implements CrewAI's `Storage` interface
(`crewai.memory.storage.interface.Storage`) wired via `ExternalMemory`, which
exists in CrewAI **1.0-1.10** (verified present in 1.5, removed in 1.11).
CrewAI **1.11+** restructured memory around a new embedding-based
`StorageBackend` protocol that expects the backend to store and search raw
embedding vectors - a poor fit for HydraDB's text-query recall. On 1.11+, use
HydraDB over MCP instead (`hydra-db/hydradb-mcp`), which exposes HydraDB's own
retrieval without a vector-store contract.

## Quick start

```python
from crewai import Crew
from crewai.memory.external.external_memory import ExternalMemory
from hydradb_crewai import HydraDBClient, HydraDBStorage

client = HydraDBClient(api_key="sk_live_...", tenant_id="your-tenant")

crew = Crew(
    agents=[...],
    tasks=[...],
    external_memory=ExternalMemory(storage=HydraDBStorage(client)),
)
crew.kickoff()
```

## Notes

- **Public API only.** `save` writes via the public knowledge path
  (`app_knowledge` → `/context/ingest`); `search` uses `POST /query`. The
  memory-family write route is not publicly exposed, so outputs are stored as
  knowledge (default `kind="knowledge"`).
- The client no longer takes a `requests.Session`; `base_url` and `timeout` still work.

## How it works

CrewAI's `ExternalMemory` delegates to a `Storage` implementation:

| CrewAI call | HydraDB |
|---|---|
| `save(value, metadata)` - after a task completes | ingest as HydraDB knowledge (`app_knowledge`) |
| `search(query, limit, score_threshold)` - before a task | hybrid recall from HydraDB |

This mirrors the pattern used by Mem0, Honcho, and Hindsight.

## Test

Install the SDK as described above before running the loopback tests.

```bash
pip install -e ".[test]"
pytest
```

## License

Apache-2.0 - Copyright (c) 2026 HydraDB
