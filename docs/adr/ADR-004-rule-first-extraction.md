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
