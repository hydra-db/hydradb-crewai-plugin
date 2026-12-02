"""Offline tests for the HydraDB CrewAI storage (no network needed)."""

import json

import responses

from hydradb_crewai import HydraDBClient, HydraDBStorage

BASE = "https://api.hydradb.com"


def _storage():
    client = HydraDBClient(api_key="k", tenant_id="test_beam", sub_tenant_id="")
    return HydraDBStorage(client)


@responses.activate
def test_search_maps_chunks_and_filters_by_score():
    responses.add(
        responses.POST,
        f"{BASE}/query",
        json={
            "success": True,
            "data": {
                "chunks": [
                    {"chunk_content": "keep me", "score": 0.9, "chunk_uuid": "a"},
                    {"chunk_content": "drop me", "score": 0.1, "chunk_uuid": "b"},
                ]
            },
            "error": None,
        },
        status=200,
    )
    results = _storage().search("q", limit=5, score_threshold=0.35)
    assert len(results) == 1
    assert results[0]["content"] == "keep me"
    assert results[0]["context"] == "keep me"
    assert results[0]["metadata"]["id"] == "a"

    sent = json.loads(responses.calls[0].request.body)
    assert "kind" not in sent
    assert sent["type"] in ("memory", "knowledge")


@responses.activate
def test_save_ingests_as_knowledge():
    responses.add(
        responses.POST,
        f"{BASE}/context/ingest",
        json={"success": True, "data": {"success_count": 1}, "error": None},
        status=200,
    )
    _storage().save("task output", metadata={"agent": "researcher"})
    body = responses.calls[0].request.body
    assert b"app_knowledge" in body
    assert b"memories" not in body
    assert b"test_beam" in body


@responses.activate
def test_save_sanitizes_reserved_and_nested_metadata(sent_item):
    """A CrewAI save must send only small, flat metadata.

    CrewAI passes the reserved key ``description`` and the nested chat
    ``messages``. The description is renamed to ``crew_description``; the chat
    and every other key are dropped, so nothing nested is sent.
    """
    responses.add(
        responses.POST,
        f"{BASE}/context/ingest",
        json={"success": True, "data": {"success_count": 1}, "error": None},
        status=200,
    )
    _storage().save(
        "task output",
        metadata={
            "description": "a reserved key",
            "messages": [{"role": "user", "content": "hi"}],
            "quality": 0.9,
            "skip": None,
        },
    )
    assert sent_item(responses.calls[0])["additional_metadata"] == {
        "source": "crewai",
        "crew_description": "a reserved key",
    }


def test_extract_text_unwraps_envelope_with_trailing_context():
    """Recall text may be an envelope JSON plus trailing 'Extra context'."""
    from hydradb_crewai.client import _extract_text

    raw = (
        '{"content": {"text": "Ship Friday."}, "document_metadata": {"a": "b"}}'
        "\n\nExtra context: The beta ships Friday."
    )
    out = _extract_text(raw)
    assert out.startswith("Ship Friday.")
    assert "Extra context:" in out
    assert "document_metadata" not in out
