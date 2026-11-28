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
