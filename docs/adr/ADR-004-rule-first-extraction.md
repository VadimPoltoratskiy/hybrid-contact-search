# ADR-004: Rule-first, document-level extraction with function calling

- Status: Accepted (transcribed from DESIGN.md §4, ADR-4)
- Date: 2026-11-28
- Related: P3, P5, AC-12, ADR-007 (which model runs the extraction)

## Context
LLM metadata extraction (A6) is the largest token cost of ingestion. Warehouse text is
untrusted and may contain instructions.

## Decision
- Deterministic parsers first: regex and parsers for emails, phones, zips, prices, bed/bath
  counts, dates and the controlled feature vocabulary.
- Only documents with free text the rules could not resolve go to the LLM, **once per document,
  not per chunk**, via function calling with the closed `extract_contact_signals` schema
  (DESIGN §3.2).
- Output is validated; features are mapped onto the controlled vocabulary; invalid output goes
  to the dead-letter store (AC-12). Document-level results are copied onto each chunk.

## Consequences
- About 3-4x cheaper than per-chunk or no-rules extraction (DESIGN §3.6), and more deterministic.
- Rules need maintenance as sources evolve.
- Pet project: rules in `domain/rules.py`, LLM step in `domain/extraction.py` behind the
  `ChatModel` port; tests assert one LLM call per document, for leftovers only.

## Amendment 2026-11-29: gazetteer place scan is part of the rules step
User-approved (options 1 and 3 of the 2026-11-29 investigation). Spec: SPEC-02 S02-AC-37..39,
decision S02-Q16.

**Evidence.** Under the live OpenAI provider, 19 chunks (11 `showing_notes`, 8
`open_house_signins`) were stored with `zip`/`geohash6` = null although the gazetteer knows
their place. Their only place reference is a bare street name in free text ("liked the condo at
Sparrow Way", "Toured the house on Copper Way"). The rules did not detect streets, so location
depended only on the model's `addresses`, and `gpt-4.1-mini` returns addresses only for full
postal addresses (`["14 Swallow Drive"]` for "lives at 14 Swallow Drive", nothing for "like
this one on Swallow Drive"). Query-time relaxation never drops a location filter (SPEC-04:
drop timeframe, widen geohash6 to geohash5, drop features), so these chunks could never surface
for place-naming queries. This caused all 6/6 possible-new-lead misses and the 2 descriptive
no-name misses under OpenAI. The fake chat model's extraction used the gazetteer scan, so the
gap was invisible offline (see ADR-007 amendment).

**Decision.**
- The deterministic rules include a gazetteer scan of the document text for known place names
  (streets, neighbourhoods, cities, zips), returning matches in text order. The gazetteer
  adapter already has this scan; it is exposed through the `Geocoder` port as an async method
  next to `geocode` (for example `find_places(text)`), so the domain does not import the adapter.
- A7 candidate order: structured addresses, then validated model `addresses`, then rule place
  mentions in text order, then rule-found zips. The first gazetteer match wins (unchanged
  first-match semantics).
- Leftover rule: a rule place mention that geocodes counts as a resolved location, so a
  document whose names and location are resolved by rules and structured columns makes no
  model call (P5).
- Places never set `tenant_id`, `agent_ids`, contact keys, links or any other scope (P2).

**Consequences.**
- Geo fields for bare street names no longer depend on which chat model runs.
- Slightly fewer model calls: documents with a key and a street name now skip the model.
- **Operational:** content hashes cover the canonical document only, not pipeline logic, so an
  existing database keeps its old null geo fields for unchanged documents (they are counted
  `skipped`). After deploying this change, rebuild each database from scratch: drop it
  (`hcs_fake`, `hcs_openai`), re-apply indexes, re-seed contacts, and re-run `hcs ingest --all`.
- Open refinement (SPEC-02 S02-Q17): whether fine mentions (streets, neighbourhoods) should be
  tried before coarse ones (cities, zips) among the rule mentions.
