# ADR-009: Offline gazetteer replaces Azure Maps

- Status: Accepted
- Date: 2026-11-28
- Related: BLUEPRINT "Defaults I chose" (offline gazetteer); ADR-002; AC-5; DESIGN A7, B2

## Context
The design geocodes addresses (A7) and query locations (B2) with Azure Maps. The pet project has
synthetic places only, must run offline, and needs deterministic tests.

## Decision
- `hcs synth` generates a gazetteer (streets, neighbourhoods, cities, zips with coordinates)
  together with the synthetic data, under `HCS_DATA_DIR`.
- `adapters/gazetteer` implements the `Geocoder` port: a normalised-string lookup returning
  `lat`, `lng`, `zip`, `city`, `neighbourhood` and the match precision.
- Geohash5/6 and neighbours are computed in `domain/geohash.py` (ADR-002).
- Query side: a fine match becomes geohash6 + 8 neighbours; a coarse match becomes zip or city;
  an unknown location is dropped (closed filter schema, DESIGN §3.5).
- `HeuristicChatModel` uses the same gazetteer to spot `location_text`.

## Consequences
- No API key, no network, no geocoding cost; same seed gives the same coordinates.
- Real-world addresses are not supported; a real geocoder can be added behind the same port.
- Geocoding stays server-side, so LLM output never supplies coordinates (P3).

## Amendment 2026-11-29: query-side gazetteer fallback
User-approved fix. Spec: SPEC-04 S04-AC-21, S04-AC-54..S04-AC-58, decision S04-Q26. Related:
SPEC-02 S02-AC-37, S02-AC-41 (the same place scan and fine-first rule on the ingest side);
ADR-004 amendment (the scan exposed through the `Geocoder` port); ADR-007 amendment.

**Evidence.** Live `gpt-4.1-mini` at temperature 0, 10 parses per query. "people living by
Hollowmere" returned `location_text` in 6/10 (11/15 on a rerun). Each miss returned
`{"semantic_text": "people living by Hollowmere"}` with no `location_text`, so it was not a
name confusion. "people living in Hollowmere" returned it 9/10, "contacts in the Hollowmere
neighbourhood" 10/10, "people living by Hollowmere Road" 10/10, and the other 15 location-only
golden queries (streets, zips, Brackenridge) 10/10. Hollowmere is a fictional fine-precision
neighbourhood (`nb_0004`). The query side had no fallback: only the parsed `location_text` was
geocoded, so a miss meant no geohash pre-filter on the vector retriever and no `geoWithin`
clause on the lexical retriever. A location-less parse is a valid parse, so the in-process parse
cache (LRU 1024, keyed by normalised query and `today`) kept the miss for the life of the
process. `HeuristicChatModel.parse_query` already finds places with the gazetteer, so the
offline (fake provider) eval could not show the miss.

**Decision.**
- On the hybrid path and in eval `semantic` mode, when the validated parse has no
  `location_text` (absent, null, dropped by validation, or a malformed parse), the server scans
  the normalised query text with the existing `Geocoder.find_places` scan. If any place
  matches, it uses the first fine-precision match (street, neighbourhood) in text order, else
  the first coarse match (city, zip) in text order, the same fine-first rule as SPEC-02
  S02-AC-41.
- The fallback place builds the same location plan as a model-provided one (geohash6 ring,
  zip or city, AC-5), so the vector pre-filter, the lexical near clause, relaxation and the
  set-semantics fusion (ADR-003 amendment) behave as if the model had returned that place.
- Fallback only: a model-provided location that geocodes is never overridden or re-checked.
- The scan runs at the server-side location step, after the parse cache, so cached
  location-less parses benefit too; the parse cache is unchanged.
- The router (B1), lexical baseline, degraded and flag-off paths never scan (P1-LEX). The
  fallback adds no model call and no vector call (P5).
- The query text only selects gazetteer entries; their canonical values form the filter, and
  the text never sets scope, tenant or agent fields (P2, P3).
- The in-process applied-filter trace records `location_source` (`model`,
  `gazetteer_fallback` or null). The HTTP response and the search record are unchanged.

**Consequences.**
- Location filtering for place-naming queries no longer depends on the parse model returning
  `location_text` every time.
- The fallback cannot recover a place the gazetteer does not know, and it cannot tell a place
  name used for something else (for example in a street-like name the gazetteer lacks) from a
  location request; the fine-first, text-order rule decides deterministically.
- Offline eval still cannot show the original miss, because the fake parse already uses the
  gazetteer. Hermetic tests use scripted location-less parses; live validation is by repeated
  parses under the OpenAI provider (for example 10 searches of "people living by Hollowmere"
  in one process all carry the Hollowmere location, whatever the trace's `location_source`).
