"""Offline tests for the HydraDB CrewAI storage (loopback HTTP, no network needed)."""

import json
from importlib.metadata import version

import pytest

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


def test_save_sanitizes_reserved_and_nested_metadata(httpserver, sent_item):
    """A CrewAI save must send only small, flat metadata.

    CrewAI passes the reserved key ``description`` and the nested chat
    ``messages``. The description is renamed to ``crew_description``; the chat
    and every other key are dropped, so nothing nested is sent.
    """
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
    assert sent_item(httpserver.log[0][0])["additional_metadata"] == {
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


def test_database_and_collection_reach_the_v2_api(httpserver):
    httpserver.expect_request("/query", method="POST").respond_with_json(
        {"success": True, "data": {"chunks": []}, "error": None}, status=200
    )
    client = HydraDBClient(api_key="k", database="db1", collection="team", base_url=httpserver.url_for(""))
    assert client.query("q") == []
    request = httpserver.log[0][0]
    assert request.headers.get("API-Version") == "2"
    body = request.get_json()
    assert (body.get("database"), body.get("collection")) == ("db1", "team")
    assert not {"tenant_id", "sub_tenant_id"} & set(body)


def test_delete_sends_v2_scope(httpserver):
    httpserver.expect_request("/context", method="DELETE").respond_with_json(
        {"success": True, "data": {"deleted_count": 1, "results": []}, "error": None}, status=200
    )
    client = HydraDBClient(api_key="k", database="db1", base_url=httpserver.url_for(""))
    client.delete(["a"])
    body = httpserver.log[0][0].get_json()
    assert body.get("database") == "db1"
    assert not {"tenant_id", "sub_tenant_id"} & set(body)


def test_old_and_new_names_are_aliases():
    import pytest

    old = HydraDBClient(api_key="k", tenant_id="db1", sub_tenant_id="team")
    new = HydraDBClient(api_key="k", database="db1", collection="team")
    assert (old.database, old.collection) == (new.tenant_id, new.sub_tenant_id) == ("db1", "team")
    with pytest.raises(ValueError):
        HydraDBClient(api_key="k", tenant_id="a", database="b")
    with pytest.raises(ValueError):
        HydraDBClient(api_key="k")


def test_old_attribute_names_change_the_scope_of_every_request(httpserver):
    ok = {"success": True, "data": {"chunks": [], "deleted_count": 0, "results": []}, "error": None}
    for path, method in (("/query", "POST"), ("/context", "DELETE")):
        httpserver.expect_request(path, method=method).respond_with_json(ok, status=200)
    client = HydraDBClient(api_key="k", database="db1", collection="team", base_url=httpserver.url_for(""))
    client.tenant_id = "db2"
    client.sub_tenant_id = "other"
    assert (client.database, client.collection) == ("db2", "other")
    client.query("q")
    client.delete(["a"])
    for request, _ in httpserver.log:
        body = request.get_json()
        assert (body.get("database"), body.get("collection")) == ("db2", "other")


def test_every_request_names_the_plugin_and_its_version(httpserver):
    httpserver.expect_request("/query", method="POST").respond_with_json(
        {"success": True, "data": {"chunks": []}, "error": None}, status=200
    )
    httpserver.expect_request("/context/ingest", method="POST").respond_with_json(
        {"success": True, "data": {"success": True, "results": []}, "error": None}, status=200
    )
    storage = _storage(httpserver)
    storage.search("q")
    storage.save("task output")
    expected = f"hydradb-crewai-plugin/{version('crewai-hydradb')}"
    assert [request.headers.get("X-HydraDB-Client") for request, _ in httpserver.log] == [expected, expected]


@pytest.mark.parametrize(
    ("sdk_version", "supported"),
    [("2.1.8", True), ("2.1.11", True), ("2.2.0", True), ("2.10.0", True)]
    + [(v, False) for v in ("2.1.7", "2.1.9", "2.1.10", "3.0.0", "2.2.0-beta.1", None)],
)
def test_supported_sdk_versions(sdk_version, supported):
    from hydradb_crewai.client import _sdk_supported

    assert _sdk_supported(sdk_version) is supported
