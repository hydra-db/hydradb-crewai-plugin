"""CrewAI external-memory storage backed by HydraDB.

CrewAI's ``ExternalMemory`` delegates to a ``Storage`` implementation with two
core operations: ``save`` (persist a task output) and ``search`` (recall
relevant history). This maps ``save`` → HydraDB ingest and ``search`` → HydraDB
recall, so a crew's memory lives in HydraDB and persists across runs.

``ExternalMemory`` and the ``Storage`` interface exist only in CrewAI 1.0 to
1.9.x. CrewAI 1.10.0 removed them, so this module refuses to import on any
other CrewAI version.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from .client import HydraDBClient

logger = logging.getLogger("hydradb_crewai")

SUPPORTED_CREWAI = ">=1.0,<1.10"


def _crewai_import_error(exc: ImportError) -> ImportError:
    """Build an ImportError that says which CrewAI is installed and what to do."""
    try:
        found = version("crewai")
    except PackageNotFoundError:
        return ImportError(
            f"crewai-hydradb needs crewai{SUPPORTED_CREWAI}, but crewai is not "
            f'installed. Install it with: pip install "crewai{SUPPORTED_CREWAI}"'
        )
    major_minor = tuple(int(p) for p in re.findall(r"\d+", found)[:2])
    if (1, 0) <= major_minor < (1, 10):
        # A supported version that still fails to import: show the real cause.
        return ImportError(
            f"crewai {found} is installed, but crewai.memory.storage.interface "
            f"could not be imported: {exc}"
        )
    message = (
        f"crewai-hydradb supports crewai{SUPPORTED_CREWAI} only, but crewai "
        f"{found} is installed. Install a supported version with: "
        f'pip install "crewai{SUPPORTED_CREWAI}".'
    )
    if major_minor >= (1, 10):
        message += (
            " CrewAI 1.10.0 removed ExternalMemory and the Storage interface that "
            "this plugin uses. On CrewAI 1.10 or later, use HydraDB over MCP instead."
        )
    return ImportError(message)


try:
    from crewai.memory.storage.interface import Storage as _BaseStorage
except ImportError as _exc:
    raise _crewai_import_error(_exc) from _exc


# The server refuses item metadata larger than this (compact JSON, UTF-8 bytes).
MAX_METADATA_BYTES = 1024
# CrewAI's task description is kept, truncated to this many UTF-8 bytes.
MAX_DESCRIPTION_BYTES = 512
_ELLIPSIS = "..."


def _metadata_size(meta: dict[str, Any]) -> int:
    """Byte size of ``meta`` as the server measures it.

    The server uses Go's JSON encoder without HTML escaping. That gives the same
    bytes as this compact ``json.dumps``, except that Go always writes U+2028 and
    U+2029 as 6-byte ``\\u`` escapes (3 bytes each here).
    """
    text = json.dumps(meta, separators=(",", ":"), ensure_ascii=False)
    return len(text.encode("utf-8")) + 3 * (text.count("\u2028") + text.count("\u2029"))


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Cut ``text`` to at most ``max_bytes`` UTF-8 bytes, never inside a character."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    if max_bytes <= len(_ELLIPSIS):
        return ""
    cut = raw[: max_bytes - len(_ELLIPSIS)].decode("utf-8", "ignore")
    return cut + _ELLIPSIS


def build_save_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Return the metadata that ``save`` sends for one CrewAI output.

    CrewAI passes ``{"description": <task description>, "messages": <full chat>}``.
    Only ``source`` and the task description (as ``crew_description``) are kept.
    The chat is dropped: it repeats the task and the output, it contains the
    system prompt and old recalled memories, and it is usually larger than the
    server limit. Other keys are dropped too. The result is never larger than
    ``MAX_METADATA_BYTES``.
    """
    meta: dict[str, Any] = {"source": "crewai"}
    description = (metadata or {}).get("description")
    if description is None or description == "":
        return meta
    # Replace lone surrogates, which cannot be encoded as UTF-8.
    description = str(description).encode("utf-8", "replace").decode("utf-8")


    def fits(max_bytes: int) -> bool:
        cut = _truncate_utf8(description, max_bytes)
        return _metadata_size({**meta, "crew_description": cut}) <= MAX_METADATA_BYTES

    # JSON escapes can make the description larger than its UTF-8 bytes (a
    # control character becomes 6 bytes), so search for the longest prefix that
    # fits instead of guessing from the overflow.
    low, high = 0, MAX_DESCRIPTION_BYTES
    while low < high:
        mid = (low + high + 1) // 2
        if fits(mid):
            low = mid
        else:
            high = mid - 1
    cut = _truncate_utf8(description, low)
    if cut:
        meta["crew_description"] = cut
    return meta


class HydraDBStorage(_BaseStorage):
    """A CrewAI ``Storage`` that reads and writes HydraDB memory.

    Example::

        from crewai import Crew
        from crewai.memory.external.external_memory import ExternalMemory
        from hydradb_crewai import HydraDBClient, HydraDBStorage

        crew = Crew(
            agents=[...],
            tasks=[...],
            external_memory=ExternalMemory(
                storage=HydraDBStorage(
                    HydraDBClient(api_key="sk_live_...", tenant_id="your-database")
                )
            ),
        )
    """

    def __init__(
        self,
        client: HydraDBClient,
        kind: str = "knowledge",
        infer: bool = True,
    ) -> None:
        self.client = client
        self.kind = kind
        self.infer = infer

    def save(self, value: Any, metadata: dict[str, Any] | None = None) -> None:
        """Persist a task output into HydraDB.

        Only ``source`` and the task description are stored as metadata (see
        :func:`build_save_metadata`). If the save fails, a warning is logged on
        the ``hydradb_crewai`` logger and the error is raised again.
        """
        text = value if isinstance(value, str) else str(value)
        try:
            self.client.add_text(
                text, infer=self.infer, metadata=build_save_metadata(metadata)
            )
        except Exception as exc:
            # CrewAI catches this error and shows it only for verbose agents, so
            # without this warning the crew finishes and nothing is stored.
            logger.warning(
                "HydraDB save failed; this CrewAI output was NOT stored: %s: %s",
                type(exc).__name__,
                exc,
            )
            raise

    async def asave(self, value: Any, metadata: dict[str, Any] | None = None) -> None:
        """Async ``save``. CrewAI's ``ExternalMemory.asave`` calls it."""
        await asyncio.to_thread(self.save, value, metadata)

    def search(
        self,
        query: str,
        limit: int = 3,
        score_threshold: float = 0.35,
    ) -> list[dict[str, Any]]:
        """Recall relevant history for the current task."""
        chunks = self.client.query(query, kind=self.kind, max_results=limit)
        results: list[dict[str, Any]] = []
        for chunk in chunks:
            if chunk.score is not None and chunk.score < score_threshold:
                continue
            results.append(
                {
                    "content": chunk.text,
                    "context": chunk.text,
                    "memory": chunk.text,
                    "score": chunk.score,
                    "metadata": {
                        "source_title": chunk.source_title,
                        "id": chunk.id,
                        **chunk.metadata,
                    },
                }
            )
        return results

    async def asearch(
        self,
        query: str,
        limit: int = 3,
        score_threshold: float = 0.35,
    ) -> list[dict[str, Any]]:
        """Async ``search``. CrewAI calls it from ``Crew.akickoff()``."""
        return await asyncio.to_thread(self.search, query, limit, score_threshold)

    def reset(self) -> None:
        """No bulk reset over the public API; delete by id via the client."""
        return None
