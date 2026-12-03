"""Regression tests: oversized save metadata, silent save errors, wrong CrewAI
version, and missing async methods.

The four tests in the first group and test_network_error_is_logged_and_raised
fail before 0.2.0 (also on the SDK bridge client) and pass from 0.2.0.
"""

import asyncio
import importlib
import importlib.metadata
import json
import logging
import sys

import socket

import pytest

from hydradb_crewai import HydraDBClient, HydraDBError, HydraDBStorage

SERVER_CAP = 1024  # the server's limit for item metadata (compact JSON bytes)
OK = {"success": True, "data": {"success_count": 1}, "error": None}


def _storage(base_url, api_key="k"):
    return HydraDBStorage(HydraDBClient(api_key=api_key, tenant_id="db", base_url=base_url))


def _server_size(meta):
    """Size as the server measures it (Go: U+2028/U+2029 become 6-byte escapes)."""
    text = json.dumps(meta, separators=(",", ":"), ensure_ascii=False)
    return len(text.encode()) + 3 * (text.count("\u2028") + text.count("\u2029"))


def _crewai_save_metadata(description=None):
    """The shape that CrewAI 1.0-1.9.3 passes to Storage.save: the task
    description plus the full chat (system, user with recalled memories,
    assistant)."""
    desc = description or (
        "Write a short release checklist for the Friday production deploy "
        "of the billing service."
    )
    return {
        "description": desc,
        "messages": [
            {"role": "system", "content": "You are Researcher.\nYour personal goal is: g"},
            {
                "role": "user",
                "content": "\nCurrent Task: " + desc + "\n\nExternal memories:\n- " + "x" * 400,
            },
            {
                "role": "assistant",
                "content": "Thought: I now know the final answer\nFinal Answer: " + "step " * 120,
            },
        ],
    }


def _import_storage_with(monkeypatch, crewai_version):
    """Import hydradb_crewai.storage again as if CrewAI had no Storage interface
    (the case on CrewAI 1.10+) and ``crewai_version`` were installed."""

    def fake_version(name):
        if name != "crewai":
            return importlib.metadata.version(name)
        if crewai_version is None:
            raise importlib.metadata.PackageNotFoundError(name)
        return crewai_version

    monkeypatch.setitem(sys.modules, "crewai.memory.storage.interface", None)
    monkeypatch.setattr(importlib.metadata, "version", fake_version)
    monkeypatch.delitem(sys.modules, "hydradb_crewai.storage")
    return importlib.import_module("hydradb_crewai.storage")


# --- The four regression tests ---------------------------------------------


def test_save_metadata_fits_server_cap(httpserver, sent_item):
    httpserver.expect_request("/context/ingest", method="POST").respond_with_json(OK)
    _storage(httpserver.url_for("")).save("the task output", metadata=_crewai_save_metadata())
    meta = sent_item(httpserver.log[0][0])["additional_metadata"]
    assert _server_size(meta) <= SERVER_CAP, f"{_server_size(meta)} bytes > {SERVER_CAP}"
    assert "messages" not in meta


def test_save_failure_is_logged_and_raised(httpserver, caplog):
    httpserver.expect_request("/context/ingest", method="POST").respond_with_json(
        {
            "success": False,
            "data": None,
            "error": {"code": "INVALID_INPUT", "message": "document_metadata is too large"},
        },
        status=400,
    )
    with caplog.at_level(logging.WARNING, logger="hydradb_crewai"):
        with pytest.raises(HydraDBError):
            _storage(httpserver.url_for("")).save("out", metadata={"description": "d"})
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("HydraDB save failed" in r.getMessage() for r in warnings)
    assert any("document_metadata is too large" in r.getMessage() for r in warnings)


def test_wrong_crewai_version_fails_fast(monkeypatch):
    """CrewAI 1.10+ has no crewai.memory.storage.interface. The import must fail
    with a clear error, not fall back to a dummy base class."""
    with pytest.raises(ImportError) as err:
        _import_storage_with(monkeypatch, "1.15.48")
    message = str(err.value)
    assert "1.15.48" in message
    assert ">=1.0,<1.10" in message
    assert "MCP" in message


def test_async_interface_exists(httpserver):
    """Crew.akickoff() calls storage.asearch()/asave(); if they are missing,
    CrewAI swallows the AttributeError and recall is lost."""
    httpserver.expect_request("/query", method="POST").respond_with_json(
        {"success": True, "data": {"chunks": [{"chunk_content": "hit", "score": 0.9}]}}
    )
    httpserver.expect_request("/context/ingest", method="POST").respond_with_json(OK)
    storage = _storage(httpserver.url_for(""))
    results = asyncio.run(storage.asearch("q", limit=3, score_threshold=0.35))
    assert [r["content"] for r in results] == ["hit"]
    asyncio.run(storage.asave("out", {"description": "d"}))
    assert [req.path for req, _ in httpserver.log] == ["/query", "/context/ingest"]


# --- Edge cases of the fix ---------------------------------------------------


@pytest.mark.parametrize(
    "description",
    [
        "a" * 5000,  # ASCII, long
        "日本語" * 400,  # 3-byte characters
        "🙂" * 400,  # 4-byte characters
        '"\\\n\t' * 400,  # characters that JSON escapes to 2 bytes
        "\x01" * 400,  # control characters: 6-byte escapes
        "\u2028" * 400,  # 6-byte escapes on the server only
    ],
)
def test_build_save_metadata_never_exceeds_cap(description):
    from hydradb_crewai.storage import build_save_metadata

    meta = build_save_metadata(_crewai_save_metadata(description))
    assert _server_size(meta) <= SERVER_CAP
    assert set(meta) <= {"source", "crew_description"}
    assert meta["source"] == "crewai"
    # Truncation never cuts inside a character.
    meta.get("crew_description", "").encode("utf-8")


@pytest.mark.parametrize("filler", ["\x01", '"', "\u2028", "🙂"])
def test_escaped_description_is_shortened_not_dropped(filler):
    from hydradb_crewai.storage import build_save_metadata

    meta = build_save_metadata({"description": "Deploy billing " + filler * 600})
    assert _server_size(meta) <= SERVER_CAP
    assert meta["crew_description"].startswith("Deploy billing ")
    assert meta["crew_description"].endswith("...")


def test_build_save_metadata_keeps_short_description_and_drops_other_keys():
    from hydradb_crewai.storage import build_save_metadata

    meta = build_save_metadata(
        {"description": "Plan the deploy", "messages": [], "api_key": "secret", "agent": "a"}
    )
    assert meta == {"source": "crewai", "crew_description": "Plan the deploy"}
    assert build_save_metadata(None) == {"source": "crewai"}
    assert build_save_metadata({"description": ""}) == {"source": "crewai"}


def test_long_description_is_truncated_to_512_bytes():
    from hydradb_crewai.storage import MAX_DESCRIPTION_BYTES, build_save_metadata

    meta = build_save_metadata({"description": "é" * 1000})
    stored = meta["crew_description"]
    assert stored.endswith("...")
    assert len(stored.encode("utf-8")) <= MAX_DESCRIPTION_BYTES


def test_lone_surrogate_in_description_does_not_break_save():
    from hydradb_crewai.storage import build_save_metadata

    meta = build_save_metadata({"description": "deploy \ud800 plan"})
    assert meta["crew_description"].encode("utf-8") == b"deploy ? plan"


def test_crewai_below_1_0_error_does_not_mention_1_10(monkeypatch):
    with pytest.raises(ImportError) as err:
        _import_storage_with(monkeypatch, "0.130.0")
    assert "0.130.0" in str(err.value)
    assert "removed" not in str(err.value)


def test_missing_crewai_error_says_how_to_install(monkeypatch):
    with pytest.raises(ImportError, match=r"crewai is not installed.*>=1\.0,<1\.10"):
        _import_storage_with(monkeypatch, None)


def test_supported_crewai_that_fails_to_import_shows_the_real_cause(monkeypatch):
    with pytest.raises(ImportError, match=r"crewai 1\.9\.3 is installed, but"):
        _import_storage_with(monkeypatch, "1.9.3")


def _closed_port_url():
    """A loopback URL where nothing listens, so the connection is refused."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}"


def test_network_error_is_logged_and_raised(caplog):
    key = "sk_test_never_logged_123"
    with caplog.at_level(logging.WARNING, logger="hydradb_crewai"):
        with pytest.raises(HydraDBError):
            _storage(_closed_port_url(), api_key=key).save("out")
    assert any("HydraDB save failed" in r.getMessage() for r in caplog.records)
    # The API key never appears in the warning.
    assert not any(key in r.getMessage() or "Bearer" in r.getMessage() for r in caplog.records)
