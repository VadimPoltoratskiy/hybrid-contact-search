# ADR-002: Geohash string filters instead of geo operators in vector search

- Status: Accepted (transcribed from DESIGN.md §4, ADR-2)
- Date: 2026-11-28
- Related: AC-5, ADR-009 (gazetteer supplies coordinates)

## Context
`$vectorSearch` pre-filters support equality and range on strings, numbers, dates and booleans,
but not geo operators. Location ("near Lakeview") is a key filter for descriptive recall.

## Decision
- At ingestion (A7), store `geohash5` (~4.9 km) and `geohash6` (~1.2 km) prefixes, plus `zip`,
  `city` and `neighbourhood`, as filter fields on every chunk.
- At query time, geocode the location server-side and filter with `geohash6: {$in: cell + 8
  neighbours}`; fall back to `zip` or `city` when the match is coarse.
- Keep true `geoWithin` (circle) on the lexical side, on the `contacts` index `geo` mapping.

## Consequences
- Cell-edge effects exist; the neighbour ring handles them.
- Coarse precision is acceptable for "near X" recall.
- Relaxation can widen geohash6 to geohash5 (B4) without a new index.
- Pet project: geohash encode and neighbours are in-repo in `domain/geohash.py` (no geohash
  library); test vector `(57.64911, 10.40744)` -> `u4pruydqqvj`.
