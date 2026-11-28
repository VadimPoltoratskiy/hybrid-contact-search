"""S00-AC-14: closed vocabularies, caps and scope-free function schemas (SEC-P3)."""

from collections.abc import Iterator
from typing import Any, get_args

from contact_search.domain import contracts as c

FORBIDDEN_PROPS = {
    "tenant_id",
    "agent_ids",
    "scope",
    "contact_ids",
    "links",
    "lat",
    "lng",
    "coordinates",
}


def _property_names(schema: Any) -> Iterator[str]:
    if isinstance(schema, dict):
        props = schema.get("properties")
        if isinstance(props, dict):
            for name, sub in props.items():
                yield name
                yield from _property_names(sub)
        for key, value in schema.items():
            if key != "properties":
                yield from _property_names(value)
    elif isinstance(schema, list):
        for item in schema:
            yield from _property_names(item)


def test_s00_ac14_function_schemas_have_no_scope_fields() -> None:
    for fn in (c.PARSE_QUERY_FN, c.EXTRACT_SIGNALS_FN, c.EXPLAIN_FN):
        names = set(_property_names(fn))
        assert names
        assert not names & FORBIDDEN_PROPS, fn["name"]
        assert set(fn) <= {"name", "description", "parameters"}
        assert fn["parameters"]["type"] == "object"


def test_s00_ac14_parse_query_fn_covers_design_fields() -> None:
    props = c.PARSE_QUERY_FN["parameters"]["properties"]
    assert set(props) == {
        "name_fragment",
        "location_text",
        "property",
        "intent",
        "timeframe",
        "semantic_text",
    }
    assert set(props["property"]["properties"]) == {"type", "beds", "features"}
    assert set(props["timeframe"]["properties"]) == {"from", "to"}
    assert "unknown" in props["property"]["properties"]["type"]["enum"]
    assert "unknown" in props["intent"]["enum"]
    assert set(props["intent"]["enum"]) - {"unknown"} == set(get_args(c.Intent))
    assert set(props["property"]["properties"]["type"]["enum"]) - {"unknown"} == set(
        get_args(c.PropertyType)
    )


def test_s00_ac14_extract_signals_fn_is_design_a6() -> None:
    assert c.EXTRACT_SIGNALS_FN["name"] == "extract_contact_signals"
    props = c.EXTRACT_SIGNALS_FN["parameters"]["properties"]
    assert set(props) == {"person_names", "addresses", "property", "intent", "timeframe"}
    assert set(props["property"]["properties"]) == {"type", "beds", "features"}
    assert props["timeframe"]["type"] == "string"


def test_s00_ac14_explain_fn_shape() -> None:
    props = c.EXPLAIN_FN["parameters"]["properties"]
    assert props == {
        "text": {"type": "string"},
        "citations": {"type": "array", "items": {"type": "string"}},
    }


def test_s00_ac14_closed_vocabularies() -> None:
    assert len(get_args(c.DeadLetterReason)) == 15
    assert get_args(c.SourceName) == c.SOURCES
    assert set(get_args(c.LinkMethod)) == {"contact_id", "email", "phone", "name_geohash6"}
    assert set(get_args(c.DeadLetterStage)) == {
        "normalise",
        "extract",
        "resolve",
        "embed",
        "upsert",
    }
    assert set(get_args(c.RelaxationStep)) == {"drop_timeframe", "widen_geohash5", "drop_features"}
    assert len(get_args(c.DropReason)) == 9
    assert set(get_args(c.Role)) == {"team_lead", "agent"}


def test_s00_ac14_caps() -> None:
    assert (c.NAME_FRAGMENT_MAX_LEN, c.LOCATION_TEXT_MAX_LEN, c.SEMANTIC_TEXT_MAX_LEN) == (
        60,
        80,
        300,
    )
    assert (c.FEATURES_MAX, c.BEDS_MIN, c.BEDS_MAX, c.TIMEFRAME_MAX_YEARS) == (5, 0, 12, 10)
    assert (c.PERSON_NAMES_MAX, c.ADDRESSES_MAX) == (5, 3)
    assert (c.CHUNK_SIZE, c.CHUNK_OVERLAP, c.EMBED_BATCH_SIZE) == (1600, 200, 16)
