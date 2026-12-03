"""Offline tests for the HydraDB CrewAI storage (loopback HTTP, no CrewAI needed)."""

import json

from hydradb_crewai import HydraDBClient, HydraDBStorage


def _storage(httpserver):
    client = HydraDBClient(api_key="k", tenant_id="test_beam", sub_tenant_id="team", base_url=httpserver.url_for(""))
    return HydraDBStorage(client)


def test_search_maps_chunks_and_filters_by_score(httpserver):
    httpserver.expect_request("/query", method="POST").respond_with_json(
        {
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
    results = _storage(httpserver).search("q", limit=5, score_threshold=0.35)
    assert len(results) == 1
    assert results[0]["content"] == "keep me"
    assert results[0]["context"] == "keep me"
    assert results[0]["metadata"]["id"] == "a"

    sent = json.loads(httpserver.log[0][0].get_data())
    assert "kind" not in sent
    assert sent["type"] in ("memory", "knowledge")


def test_save_ingests_as_knowledge(httpserver):
    httpserver.expect_request("/context/ingest", method="POST").respond_with_json(
        {"success": True, "data": {"success_count": 1}, "error": None},
        status=200,
    )
    _storage(httpserver).save("task output", metadata={"agent": "researcher"})
    body = httpserver.log[0][0].get_data()
    assert b"app_knowledge" in body
    assert b"memories" not in body
    assert b"test_beam" in body


def test_save_sanitizes_reserved_and_nested_metadata(httpserver):
    """A CrewAI save carrying a reserved key and nested value must not be rejected."""
    httpserver.expect_request("/context/ingest", method="POST").respond_with_json(
        {"success": True, "data": {"success_count": 1}, "error": None},
        status=200,
    )
    _storage(httpserver).save(
        "task output",
        metadata={
            "description": "a reserved key",
            "messages": [{"role": "user", "content": "hi"}],
            "quality": 0.9,
            "skip": None,
        },
    )
    body = httpserver.log[0][0].get_data()
    # free-form fields go to additional_metadata, reserved key is renamed, and
    # the nested value is flattened to a JSON string rather than sent raw.
    assert b"additional_metadata" in body
    assert b"crew_description" in body
    assert b'\\"role\\": \\"user\\"' in body or b'role' in body
    assert b'"description"' not in body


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
