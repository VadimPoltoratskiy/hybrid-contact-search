"""Closed vocabularies, caps and function schemas shared by every layer.

Pure data, no logic (ARCH-01). The function schemas are JSON-schema dicts in OpenAI function
format. None of them has a tenant, agent, scope, contact, link or coordinate property (SEC-P3):
those values come from the server, never from a model.
"""

from typing import Any, Final, Literal

SourceName = Literal[
    "showing_notes",
    "call_summaries",
    "email_log",
    "open_house_signins",
    "listing_descriptions",
    "crm_activity",
]
SOURCES: Final[tuple[SourceName, ...]] = (
    "showing_notes",
    "call_summaries",
    "email_log",
    "open_house_signins",
    "listing_descriptions",
    "crm_activity",
)

LinkMethod = Literal["contact_id", "email", "phone", "name_geohash6"]
PropertyType = Literal["house", "condo", "townhouse", "land", "multi_family"]
Intent = Literal["buyer", "seller", "renter", "investor"]
QueryClass = Literal["name", "email", "phone", "descriptive"]
RelaxationStep = Literal["drop_timeframe", "widen_geohash5", "drop_features"]
DropReason = Literal[
    "unknown_field",
    "wrong_type",
    "too_long",
    "not_allowed",
    "out_of_range",
    "invalid_date",
    "not_geocodable",
    "too_many_items",
    "malformed",
]
DeadLetterStage = Literal["normalise", "extract", "resolve", "embed", "upsert"]
DeadLetterReason = Literal[
    "missing_id",
    "missing_tenant_id",
    "missing_agent_id",
    "invalid_event_date",
    "malformed_payload",
    "invalid_csv_value",
    "invalid_structured_value",
    "empty_text",
    "llm_error",
    "llm_malformed_output",
    "directory_error",
    "embed_error",
    "dimension_mismatch",
    "write_error",
    "tenant_conflict",
]
Precision = Literal["fine", "coarse"]
PlaceKind = Literal["street", "neighbourhood", "zip", "city"]
Role = Literal["team_lead", "agent"]
EventType = Literal["click", "open"]

# DESIGN 3.5 caps.
NAME_FRAGMENT_MAX_LEN: Final = 60
LOCATION_TEXT_MAX_LEN: Final = 80
SEMANTIC_TEXT_MAX_LEN: Final = 300
FEATURES_MAX: Final = 5
BEDS_MIN: Final = 0
BEDS_MAX: Final = 12
TIMEFRAME_MAX_YEARS: Final = 10

# SPEC-02 Contracts 4 caps.
PERSON_NAMES_MAX: Final = 5
ADDRESSES_MAX: Final = 3

# Splitter and batching (A.2, D11).
CHUNK_SIZE: Final = 1600
CHUNK_OVERLAP: Final = 200
EMBED_BATCH_SIZE: Final = 16

_PROPERTY_TYPE_ENUM: Final = ("house", "condo", "townhouse", "land", "multi_family", "unknown")
_INTENT_ENUM: Final = ("buyer", "seller", "renter", "investor", "unknown")

PARSE_QUERY_FN: Final[dict[str, Any]] = {
    "name": "parse_query",
    "description": (
        "Convert a real-estate CRM search query into structured search arguments. "
        "Omit or set null any field the query does not state."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "name_fragment": {
                "type": ["string", "null"],
                "description": "A person name mentioned in the query, if any.",
            },
            "location_text": {
                "type": ["string", "null"],
                "description": "A street, neighbourhood, zip or city mentioned in the query.",
            },
            "property": {
                "type": "object",
                "properties": {
                    "type": {"enum": list(_PROPERTY_TYPE_ENUM)},
                    "beds": {"type": ["integer", "null"]},
                    "features": {"type": "array", "items": {"type": "string"}},
                },
            },
            "intent": {"enum": list(_INTENT_ENUM)},
            "timeframe": {
                "type": ["object", "null"],
                "properties": {
                    "from": {"type": "string", "description": "ISO date (YYYY-MM-DD)."},
                    "to": {"type": "string", "description": "ISO date (YYYY-MM-DD)."},
                },
            },
            "semantic_text": {
                "type": ["string", "null"],
                "description": "The descriptive remainder of the query, for semantic search.",
            },
        },
    },
}

EXTRACT_SIGNALS_FN: Final[dict[str, Any]] = {
    "name": "extract_contact_signals",
    "parameters": {
        "type": "object",
        "properties": {
            "person_names": {"type": "array", "items": {"type": "string"}},
            "addresses": {"type": "array", "items": {"type": "string"}},
            "property": {
                "type": "object",
                "properties": {
                    "type": {"enum": list(_PROPERTY_TYPE_ENUM)},
                    "beds": {"type": "integer"},
                    "features": {"type": "array", "items": {"type": "string"}},
                },
            },
            "intent": {"enum": list(_INTENT_ENUM)},
            "timeframe": {"type": "string", "description": "free text, normalised later"},
        },
    },
}

EXPLAIN_FN: Final[dict[str, Any]] = {
    "name": "explain",
    "description": "One line explaining why the contact matches, citing the passage ids used.",
    "parameters": {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "citations": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["text", "citations"],
    },
}
