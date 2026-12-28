<p align="center">
  <img src="https://raw.githubusercontent.com/hydra-db/hydradb-crewai-plugin/main/assets/icon.png" width="96" alt="HydraDB" />
</p>

# crewai-hydradb

HydraDB as external memory for [CrewAI](https://crewai.com) agents. Your crews
recall relevant history on each task and save their outputs to
[HydraDB](https://hydradb.com), so memory survives across runs.

## Supported versions

| | Supported |
|---|---|
| CrewAI | **1.0 to 1.9.x** (`crewai>=1.0,<1.10`) |
| Python | 3.10 to 3.13 (CrewAI does not install on Python 3.14) |

This plugin uses CrewAI's `ExternalMemory` and its `Storage` interface
(`crewai.memory.storage.interface.Storage`). CrewAI **1.10.0 removed both**.
On CrewAI 1.10 or later, the plugin does not work. Use HydraDB over MCP
instead ([hydra-db/hydradb-mcp](https://github.com/hydra-db/hydradb-mcp)).

If you import the plugin with an unsupported CrewAI version, you get an
`ImportError` that names the installed version and the supported range.

## Install

Use a new virtual environment:

```bash
pip install "crewai-hydradb>=0.2.1"
```

`crewai>=1.0,<1.10` is a dependency of this package, so this command also
installs a supported CrewAI.

If your environment already has CrewAI 1.10 or later, pip downgrades CrewAI to
1.9.x. Other CrewAI packages in that environment (for example `crewai-core`)
stay at their version and can conflict. For this reason, use a new virtual
environment.

The plugin calls HydraDB through the HydraDB TypeScript SDK. Install Node.js 22
or later, then install the SDK once per user. The three Python
integrations can share this SDK install:

```bash
npm install --prefix "$HOME/.hydradb/python-plugins" --save-exact @hydradb/sdk@2.1.11
```

The plugin accepts 2.1.11 or a later 2.x version, and 2.1.8. It refuses 2.1.9,
which drops the `app_knowledge` ingest field.
Before you move an existing 2.1.8 install to 2.1.11, upgrade every HydraDB
Python plugin that shares it: older plugin releases start only with 2.1.8.
The Python client uses Node to run the SDK; it does not download dependencies at runtime.

## Prerequisites

- Node.js 22 or later, and `@hydradb/sdk@2.1.11` installed as shown above.
- A HydraDB API key and a database ([hydradb.com](https://hydradb.com)).

## Quick start

```python
from crewai import Crew
from crewai.memory.external.external_memory import ExternalMemory
from hydradb_crewai import HydraDBClient, HydraDBStorage

client = HydraDBClient(api_key="sk_live_...", database="your-database")

crew = Crew(
    agents=[...],
    tasks=[...],
    external_memory=ExternalMemory(storage=HydraDBStorage(client)),
)
crew.kickoff()
```

`database` is the name of your HydraDB database. It was called `tenant_id`
before 0.2.0, and `collection` was called `sub_tenant_id`. The old names still
work.

`Crew.kickoff_async()` and `Crew.akickoff()` also recall from HydraDB.
`HydraDBStorage` has async `asearch` and `asave` methods for CrewAI versions
that call them.

## What is stored

After each task, CrewAI calls `save` with the task output. The plugin stores:

| Field | Value |
|---|---|
| Text | The task output, as CrewAI gives it |
| Metadata `source` | `"crewai"` |
| Metadata `crew_description` | The task description, cut to 512 bytes (UTF-8) |

The plugin does **not** store the chat that CrewAI also sends (`messages`:
the system prompt, the task prompt, recalled memories and the agent turns).
Other metadata keys are not stored either. The total metadata is always
1024 bytes or less, which is the HydraDB limit.

The plugin writes through the public knowledge path (`app_knowledge` on
`POST /context/ingest`) and recalls with `POST /query` (default
`kind="knowledge"`). Both calls go through the HydraDB TypeScript SDK.
`HydraDBClient` no longer takes a `requests.Session`; `base_url` and `timeout`
still work.

## When a save fails

CrewAI catches errors from `save` and shows them only when the agent has
`verbose=True`. The crew then finishes as if the save worked.

For this reason, the plugin also logs a warning on the `hydradb_crewai`
logger, then raises the error again:

```
HydraDB save failed; this CrewAI output was NOT stored: HydraDBError: ...
```

With no logging configuration, Python prints this warning to stderr. To
send it somewhere else, configure the `hydradb_crewai` logger.

## How it works

| CrewAI call | HydraDB |
|---|---|
| `save(value, metadata)` / `asave`, after a task | ingest as HydraDB knowledge |
| `search(query, limit, score_threshold)` / `asearch`, before a task | recall from HydraDB |

## Test

Install the SDK as described above before running the loopback tests.

```bash
pip install -e ".[test]"
pytest
```

## License

Apache-2.0 - Copyright (c) 2026 HydraDB
