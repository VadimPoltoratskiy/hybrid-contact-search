# PLAN-SPEC-02: Ingestion pipeline (A1-A10) and the `hcs ingest` runner
Spec: specs/SPEC-02-ingestion.md
Phases: P02a, P02b
Execution mode: multi
Depends-on phases: P00 (P02a); P02a, P03 (P02b). P02b's integration test also uses P01's `hcs synth` output; P01 lands in wave 1, so it is present at wave 2 (Open question 2).

## Goal
Turn the six synthetic Parquet sources into enriched, filterable, embedded `contact_chunks`
linked to contacts within the tenant. Read only contracted columns inside a fixed run window,
skip unchanged documents by content hash, run rules before at most one model call per
document, and keep every run retryable with an identical result. Each run prints a
reconciliation line per source, a total line and a chunk-set digest (AC-10, AC-11, AC-12,
S02-AC-1..36). Scope fields come only from the contracted row columns.

## Cross-plan contract summary (read first)

- **Ports and domain types** come from PLAN-00. This plan uses the exact symbols listed under
  "Requests to PLAN-00". If PLAN-00 lands with different names or signatures, PLAN-00 wins. The
  P02a implementer adapts call sites and reports the drift, and never edits `ports.py` or
  `domain/models.py`. The `IngestStore` request (R2) and its domain types are word for word
  the same as PLAN-SPEC-03 R1/R3, because P02a and P03 build against this port in parallel in
  wave 1 (Open question 11). PLAN-00 is now settled: `write_document_chunks` returns
  `list[DocWriteResult]` (one per document, no aggregate `ChunkWriteResult`) and watermarks are
  read with one `get_watermarks() -> dict[str, datetime]` call (PLAN-00 "Shared contracts" and
  its request-resolution table). This plan uses those signatures.
- **Mongo adapters** `MongoIngestStore` and `MongoContactDirectory` (in
  `adapters/mongo/{ingest_store,contact_directory}.py`) come from PLAN-SPEC-03 (P03). They
  implement the `IngestStore` and `ContactDirectory` ports below. P02b only wires them.
- **Application seam.** `ingestion/pipeline.py` holds the whole run: parsing the arguments,
  the guards, the run record, the per-source loop, the per-document A3-A10 steps,
  reconciliation, the watermark, the digest, the report lines and the exit code. It returns a
  `RunOutcome`. `bootstrap/ingest.py` only builds the dependencies, prints and returns
  `outcome.exit_code`. Almost every AC is therefore proven hermetically in P02a.
- **Source reader seam.** `ingestion/extract.read_window(data_dir, source, window)` is passed
  to the pipeline as a plain callable (`read_source`), not as a port (python-architecture §3.6).
  Tests replace it with a spy to show "no row read" (S02-AC-29, S02-AC-33, S02-AC-36).

---

## Phase P02a: Ingestion, hermetic (wave 1)
Owned paths:
- `src/contact_search/domain/hashing.py`
- `src/contact_search/domain/rules.py`
- `src/contact_search/domain/extraction.py`
- `src/contact_search/domain/entity_resolution.py`
- `src/contact_search/ingestion/**`: `extract.py`, `normalise.py`, `chunking.py`,
  `pipeline.py`. The package's `__init__.py` is P00's skeleton and is not edited.
- `tests/fakes/ingest.py`: a single module, imported as `from tests.fakes.ingest import ...`.
  This is how the plan reads the BLUEPRINT path `tests/fakes/ingest` (Open question 3).
- `tests/unit/ingestion/**`: test modules, a `conftest.py` local to this directory, and the
  helper script `_determinism_run.py`.

Concurrent phases in this wave (one working tree; never touch these paths):
- P01: `src/contact_search/synth/**`, `src/contact_search/bootstrap/synth.py`, `tests/unit/synth/**`
- P03: `src/contact_search/adapters/mongo/{ingest_store,contact_directory,indexes,seed}.py`,
  `indexes/*.json`, `src/contact_search/bootstrap/indexes.py`, `tests/integration/test_store_*.py`
- P04a: `src/contact_search/domain/{filters,router,security,fusion,relaxation}.py`,
  `src/contact_search/query/**`, `src/contact_search/api/{app,auth,schemas,routes}.py`,
  `tests/fakes/search*`, `tests/unit/query/**`, `tests/unit/api/**` except
  `tests/unit/api/test_static.py`

Layer placement (cited by every task):
- `domain/*`: pure logic, stdlib + pydantic + rapidfuzz only, no I/O and no clock (ARCH-01).
- `ingestion/*`: orchestration through ports plus pure per-format helpers. It imports only
  `domain` and `ports` (ARCH-03). There are exactly two allowed exceptions:
  `ingestion.extract -> pyarrow` and `ingestion.chunking -> langchain_text_splitters`.
- `ingestion` never imports `query`, `adapters`, `config` or `bootstrap` (ARCH-03, ARCH-06).

### P02a-T1: In-memory fakes, spies and Parquet row builders
- Action: write `tests/fakes/ingest.py` (test code, not product code).
  - `InMemoryIngestStore`, which implements every `IngestStore` method (Requests to PLAN-00, R2).
    - It deep-copies everything it stores and keeps `calls: list[tuple[str, tuple]]`.
    - Fault hooks:
      - `vector_dims: int | None` (default 512), returned by `vector_index_dimensions()`;
      - `fail_write_doc_ids: set[str]`: `write_document_chunks` returns
        `DocWriteResult(doc_id, ok=False, chunks_written=0, chunks_deleted=0,
        reason="write_error")` for these documents and does not store them. Every other
        document gets `ok=True` with its real `chunks_written` / `chunks_deleted`. The fake
        returns exactly one `DocWriteResult` per input document, in input order, and never
        raises for one document (PLAN-00 contract);
      - `raise_on: dict[str, BaseException]` keyed by the PLAN-00 `IngestStore` method name
        (for example `{"get_watermarks": StoreUnavailable()}`). An unknown key raises
        `KeyError` at construction, so a test cannot hook a method the port does not have;
      - `crash_after_write_doc_ids: set[str]`, which raises `SimulatedCrash(BaseException)` from
        `commit_doc_states` after the chunks are written.
    - `iter_chunks()` is an async generator that yields deep copies of the stored
      `ChunkDocument`s sorted by `chunk_id` (typed, never raw dicts).
    - `latest_run_id()` returns the greatest stored `run_id` or `None`; `count_dead_letters(run_id)`
      counts records.
  - `InMemoryContactDirectory(contacts)`, a read-only directory that filters every lookup by
    `tenant_id`.
    - It records calls and has a `raise_for_tenants` hook that raises `StoreUnavailable`.
    - It has no write methods, so S02-AC-34 can assert that only read calls were recorded.
  - `StaticGeocoder(table)`: an exact normalised-text lookup to `GeoMatch`, recording calls.
  - `RecordingEmbedder(inner, *, model_id=None, fail_when_text_contains=None, wrong_length_for=None)`.
    It wraps `HashingEmbedder`, records every `embed_documents` batch and injects failures.
  - `RecordingChat(inner)`. It wraps `HeuristicChatModel` and appends `("extract", text)` to a
    shared `events` list, so call order can be checked.
  - `SourceReaderSpy(inner)`, which records `(source, window)` per call.
  - Row builders, one per source: `showing_note(**over)`, `call_summary(...)`, `email(...)`,
    `signin(...)`, `listing(...)`, `crm_event(...)`. They produce valid rows with every
    contracted column plus `internal_memo`.
  - `write_source(data_dir, source, rows)`, which writes
    `data_dir/warehouse/<source>.parquet` with pyarrow using SPEC-01 physical types:
    - `updated_at` is `timestamp("us", tz="UTC")`;
    - `event_date` is `date32`;
    - every sign-in column is a string;
    - `features` is `list<string>`.
- Owned paths: `tests/fakes/ingest.py`, `tests/unit/ingestion/conftest.py`
- Depends-on: none (P00 landed)
- Skills: python-architecture, langchain-openai-adapters
- Acceptance: enabler, with no AC of its own. `uv run pytest -q tests/unit/ingestion` collects
  without import errors, and `grep -nE '^\s*(import|from)\s+(openai|langchain_openai)\b'
  tests/fakes/ingest.py` prints nothing (TEST-01).
- Test command: `uv run pytest -q tests/unit/ingestion --collect-only`
- Known gotchas:
  - `SimulatedCrash` must subclass `BaseException`, so the pipeline's per-document
    `except Exception` boundary does not swallow it.
  - Keep the fakes free of `hash()`.
  - Fakes are plain classes. Do not add ABCs (python-architecture §9).
  - Add `_: IngestStore = InMemoryIngestStore()` (and the same for `ContactDirectory`) at the
    bottom of the module, so `mypy` fails if the fake drifts from the PLAN-00 port signatures.

### P02a-T2: Content hash and chunk-set digest (`domain/hashing.py`)
- Action: pure functions, ARCH-01.
  - `canonical_json(obj) -> bytes`: `json.dumps(..., sort_keys=True, separators=(",", ":"),
    ensure_ascii=False, allow_nan=False)` encoded as UTF-8.
    - A `datetime` is serialised as UTC `YYYY-MM-DDTHH:MM:SSZ`; a naive datetime is taken as UTC.
    - A `date` is serialised as `YYYY-MM-DD`.
    - Floats use the default `repr`, which is the shortest round-trip form.
  - `content_hash(doc: CanonicalDocument) -> str`: lower-case hex SHA-256 of `canonical_json`
    applied to `doc.model_dump(mode="json", exclude={"updated_at"})` (Contracts 3).
  - `chunk_set_digest(chunks: Iterable[ChunkDocument | Mapping[str, Any]]) -> str`: dump each
    `ChunkDocument` with `model_dump(mode="python")` (a mapping is used as-is), sort by
    `chunk_id`, drop `_id`, `canonical_json` each chunk, and terminate each line with `\n`. The
    result is `"sha256:" + hex` (Contracts 10). The pipeline passes the typed chunks from
    `IngestStore.iter_chunks()`; the mapping form exists for unit tests and stored documents.
- Owned paths: `src/contact_search/domain/hashing.py`, `tests/unit/ingestion/test_hashing.py`
- Depends-on: T1
- Skills: python-architecture
- Acceptance:
  - S02-AC-11: two documents that differ only in `updated_at` hash equal. A change in text,
    `tenant_id`, `attrs.agent_id` or `contact_keys` changes the hash.
  - S02-AC-7 (unit part): `chunk_set_digest` is independent of input order. It treats a naive
    and an aware UTC datetime alike, and it ignores `_id`. A `ChunkDocument` and its
    `model_dump(mode="python")` mapping give the same digest.
  - Test names: `test_s02_ac11_updated_at_excluded_from_hash`,
    `test_s02_ac7_digest_order_and_id_independent`.
- Test command: `uv run pytest -q tests/unit/ingestion/test_hashing.py -k "s02_ac11_ or s02_ac7_"`
- Known gotchas:
  - Never use the built-in `hash()`, which is salted per process (A.10). Grep
    `(^|[^_.a-zA-Z])hash\(` must print nothing.
  - Mongo returns stored datetimes naive unless the client is `tz_aware`, so normalise both forms.
  - `json.dumps` with `allow_nan=False` makes a NaN embedding fail loudly instead of hashing
    silently.

### P02a-T3: Deterministic rules (`domain/rules.py`)
- Action: `extract(text: str) -> RuleSignals` (frozen dataclass or pydantic model, defined in
  this module). The fields are `emails`, `phones` (E.164), `zips`, `prices`, `beds`, `baths`,
  `dates`, `features`, `property_type` and `intent`. It is pure (ARCH-01; ADR-004 step 1).
  - Emails: regex, then `domain.normalize` email normalisation.
  - Phones: US human formats (`+1 512-555-0142`, `(512) 555-0142`, `512.555.0142`,
    `5125550142`, `+15125550142`), then `domain.normalize` E.164. A value that cannot be
    normalised is dropped (Contracts 2).
  - Zips: `\b\d{5}\b`, excluding digits that belong to a phone match, a `$` price or a longer
    number.
  - Prices: `$450,000`, `450k`.
  - Beds and baths: `3-bed`, `3 bedrooms`, `2 baths`. A beds value outside 0-12 is dropped.
  - Dates: ISO `YYYY-MM-DD`. These are extracted but persist nowhere (Contracts 7).
  - Features, property type and intent come from the P00 controlled vocabulary in
    `domain.vocab` (R4).
  - Outputs are de-duplicated and sorted, so they are deterministic.
- Owned paths: `src/contact_search/domain/rules.py`, `tests/unit/ingestion/test_rules.py`
- Depends-on: T1
- Skills: python-architecture
- Acceptance:
  - S02-AC-13 (unit part): every rule family is extracted from a fixture sentence. A phone
    number's digits never yield a zip.
  - Test name: `test_s02_ac13_rules_extract_each_family`.
  - The ordering part of S02-AC-13 is checked in T9.
- Test command: `uv run pytest -q tests/unit/ingestion/test_rules.py -k "s02_ac13_"`
- Known gotchas:
  - Never build a regex from row text (ReDoS, security skill). All patterns are module
    constants.
  - Do not add synonyms beyond what `domain.vocab` provides (P7).
  - Call `domain.normalize` and do not re-implement E.164.

### P02a-T4: Extraction validation, leftover rule and merge (`domain/extraction.py`)
- Action: pure, SEC-P3, D7, ADR-004.
  - `validate_signals(raw: object, *, doc_id: str) -> tuple[ValidatedSignals, list[Drop]]`.
    - It raises `MalformedOutput` when `raw` is not a `dict`.
    - Unknown top-level keys are dropped with reason `unknown_field`. These include `tenant_id`,
      `agent_ids`, `contact_ids`, `links`, `embedding_model`, `lat`, `lng` and `coordinates`.
    - `person_names` items must be strings of letters, spaces, `'` and `-`, at most 60
      characters, with at most 5 items.
    - `addresses` items must be strings of at most 80 characters, with at most 3 items.
    - `property` must be a dict:
      - `type` must be in `house, condo, townhouse, land, multi_family`. `unknown` means absent
        and is not logged.
      - `beds` must be an `int`, not a `bool`, in 0-12.
      - `features` are mapped through `domain.vocab`, and unmapped items are dropped.
    - `intent` must be in `buyer, seller, renter, investor`. `unknown` means absent and is not
      logged.
    - `timeframe` is accepted and discarded (S02-Q10).
    - Each `Drop` carries `(doc_id, field, reason)` and never the value.
  - `needs_model(*, has_free_text, contact_keys, structured_names, structured_addresses,
    zips) -> bool` implements decision S02-Q2. The result is `has_free_text and
    (identity_unresolved or location_unresolved)`, where:
    - identity is unresolved when there is no contact key and no structured person name;
    - location is unresolved when there is no structured address and no zip (from the rules or
      a structured column).
  - `merge_signals(rules, structured, model) -> DocumentSignals` applies this precedence:
    - for `property_type`, `beds` and `intent`: structured, then rules, then model, and the
      model fills only fields that are empty;
    - `features` is the sorted union of the structured and rule features, and the model fills
      it only when that union is empty (Open question 5);
    - `person_names` and `addresses` are ordered unions: structured first, then model,
      de-duplicated by normalised form.
- Owned paths: `src/contact_search/domain/extraction.py`, `tests/unit/ingestion/test_extraction.py`
- Depends-on: T3
- Skills: python-architecture, security, langchain-openai-adapters
- Acceptance:
  - S02-AC-16: scripted dicts with a bad enum, `beds: 40`, `beds: True`, an unmapped feature,
    an extra field, six names and a 90-character address. Each yields the validated signals
    and exactly one `Drop` per removed item or field. A rule value beats a conflicting model
    value. A model value fills an empty field. Names and addresses are unions.
  - S02-AC-18 (unit part): `validate_signals` output never contains a scope, link,
    embedding-model or coordinate key.
  - S02-AC-14 and S02-AC-15 (unit part): truth table for `needs_model`.
  - Test names: `test_s02_ac16_*`, `test_s02_ac18_validator_drops_scope_fields`,
    `test_s02_ac14_needs_model_when_identity_or_location_unresolved`,
    `test_s02_ac15_no_model_when_resolved_or_no_free_text`.
- Test command: `uv run pytest -q tests/unit/ingestion/test_extraction.py -k "s02_ac14_ or s02_ac15_ or s02_ac16_ or s02_ac18_"`
- Known gotchas:
  - `isinstance(True, int)` is true. Reject `bool` explicitly.
  - Accept `object` and never call `model_validate` on the raw dict as a whole, because AC-4
    and S02-AC-16 need per-field drops.
  - The enum lists here are validation. The adapter's schema enums only guide the model.

### P02a-T5: Entity resolution (`domain/entity_resolution.py`)
- Action: pure, D10, DESIGN A8.
  - `normalise_name(s)`: NFKD, strip combining marks, casefold, collapse whitespace.
  - `deterministic_links(by_contact_id, by_email, by_phone) -> list[ContactLink]`.
    - Each argument is the list of `ContactRef` already returned by the tenant-scoped directory.
    - Every link has confidence 1.0.
    - When several keys hit one contact, the method is the strongest, in the order
      `contact_id` > `email` > `phone`.
  - `fuzzy_links(person_names, candidates) -> list[ContactLink]`.
    - Only names with two or more tokens count.
    - A candidate links when `rapidfuzz.distance.JaroWinkler.similarity(norm(name),
      norm(first + " " + last)) >= 0.9` for at least one name.
    - `confidence = round(max_score, 4)` and `method = "name_geohash6"`.
  - `finalise(links) -> (links_sorted_by_contact_id, contact_ids_sorted_distinct)`.
  - The orchestrator in T9 calls the fuzzy step only when the deterministic step returned no
    link and the document has a `geohash6`.
- Owned paths: `src/contact_search/domain/entity_resolution.py`, `tests/unit/ingestion/test_entity_resolution.py`
- Depends-on: T1
- Skills: python-architecture, security
- Acceptance:
  - S02-AC-22: each key type links with confidence 1.0 and its method, and a multi-key hit
    takes the strongest method.
  - S02-AC-23: a pair scoring at least 0.9 links and a pair scoring 0.89 does not (pick the name
    pairs by computing scores in the test). The stored confidence equals the rounded score. A
    single-token name never links, and neither does a "last first" order.
  - S02-AC-25: links are sorted and `contact_ids` are sorted and distinct.
  - Test names: `test_s02_ac22_*`, `test_s02_ac23_*`, `test_s02_ac25_links_sorted_and_contact_ids_distinct`.
- Test command: `uv run pytest -q tests/unit/ingestion/test_entity_resolution.py -k "s02_ac22_ or s02_ac23_ or s02_ac25_"`
- Known gotchas:
  - Compare the raw score with 0.9 before rounding. A score of 0.89996 rounds to 0.9 and must
    not link.
  - Use `JaroWinkler.similarity` with its default `prefix_weight=0.1`.
  - The module does no lookups. Tenant isolation comes from the directory calls in T9
    (S02-AC-24 is tested there).

### P02a-T6: Source contracts and windowed extract (`ingestion/extract.py`)
- Action: A1 and A2 (ARCH-03 pyarrow exception).
  - `SOURCES` is a tuple of the six source names in Contracts 1 order.
  - `CONTRACT: Mapping[source, tuple[column, ...]]` copies Contracts 1 exactly. Each source
    also has a key-column constant.
  - `read_window(data_dir: Path, source: str, window: SourceWindow) -> list[dict[str, Any]]`.
    - It calls `pyarrow.parquet.read_schema` first. A missing file raises
      `SourceUnavailable(source, "source_unreadable")`. A missing contracted column raises
      `SourceUnavailable(source, "missing_column")`.
    - Only after that check does it call `pq.read_table(path, columns=list(CONTRACT[source]))`.
    - It keeps the rows where `updated_at` is not null and
      `(window.from_ is None or updated_at > window.from_) and updated_at <= window.to`.
    - It returns `to_pylist()` rows in file order.
- Owned paths: `src/contact_search/ingestion/extract.py`, `tests/unit/ingestion/test_extract.py`
- Depends-on: T1
- Skills: python-architecture, security
- Acceptance:
  - S02-AC-1 (extract part): a row with `internal_memo="SYNTH-CANARY-x"` yields dicts without
    that key.
  - S02-AC-2 (window part): a row with `updated_at == watermark` is excluded, one equal to
    `run_upper_bound` is included, one later than it is excluded, and a null `updated_at` is
    not read.
  - S02-AC-5 (extract part): a missing file or a dropped column raises `SourceUnavailable`.
  - Test names: `test_s02_ac1_extract_reads_contracted_columns_only`,
    `test_s02_ac2_window_bounds`, `test_s02_ac5_missing_file_or_column`.
- Test command: `uv run pytest -q tests/unit/ingestion/test_extract.py -k "s02_ac1_ or s02_ac2_ or s02_ac5_"`
- Known gotchas:
  - The external name in import-linter is `pyarrow`, but the import is `import pyarrow.parquet
    as pq`. Only this module may import pyarrow.
  - pyarrow returns tz-aware datetimes only for tz-typed columns. Coerce naive values to UTC
    before comparing.
  - mypy needs a `pyarrow` missing-imports override (R7).
  - The file path is fixed: `data_dir / "warehouse" / f"{source}.parquet"`. Never build a path
    from row data.

### P02a-T7: Per-format normalisation to the canonical document (`ingestion/normalise.py`)
- Action: A3 (Contracts 1-2). `normalise(source, row) -> NormalisedRow | Rejected(reason)`.
  - `NormalisedRow` is a dataclass in this module holding `doc: CanonicalDocument` and
    `has_free_text: bool`. `has_free_text` is not part of the hashed document.
  - Text normalisation: NFC; control characters other than `\n` removed; runs of spaces and
    tabs collapsed; lines trimmed; paragraph breaks kept.
  - The checks, in this order, each give the first matching reason code:
    1. `missing_id`
    2. `missing_tenant_id`
    3. `missing_agent_id` (D8)
    4. `invalid_event_date`
    5. `malformed_payload`
    6. `invalid_csv_value`
    7. `invalid_structured_value`
    8. `empty_text`
  - `showing_notes`: text is `note`. `contact_id` and `listing_id` are copied.
  - `call_summaries`: text is `summary`, and `phone` is a contact key.
  - `email_log`: text is `subject + "\n\n" + body_snippet`. Contact keys are `from` plus every
    address in `to` split on `, `. A value of the form `"Display" <addr>` contributes only the
    address, and the display name is not a person name.
  - `open_house_signins`:
    - Every value is trimmed, and `""` becomes null.
    - A `signin_date` that is non-empty but not a valid ISO date gives `invalid_csv_value`. An
      empty one gives `invalid_event_date`.
    - `name` is a structured person name, and `address_free` is a structured address.
    - Text is `name`, `comment` and `address_free` joined with `\n`, nulls skipped.
  - `listing_descriptions`:
    - `beds` outside 0-12 gives `invalid_structured_value`.
    - Text is one deterministic line,
      `f"{property_type}, {beds} beds, {baths} baths, features: {', '.join(features)}, price {price}"`,
      then `\n\n`, then `description`.
    - `street_address`, `zip` and `city` go into `structured`.
    - `seller_contact_id` becomes `contact_keys.contact_id`.
  - `crm_activity`:
    - `json.loads(payload)` must give a dict; otherwise the reason is `malformed_payload`.
    - Only the allow-listed paths `note`, `channel`, `listing_id` and `address` are kept, in
      that order.
    - Text is `event_type`, then one `path: value` line per present path. Non-string scalars
      are rendered with `json.dumps`.
    - Payload `address` is a structured address.
  - Emails and phones are normalised with `domain.normalize`, and an unnormalisable key is
    dropped.
  - `event_date` is an ISO date in UTC.
  - `has_free_text` is true when any of these is non-empty: `note`, `summary`, `subject` or
    `body_snippet`, `comment`, `description`, or payload `note`.
- Owned paths: `src/contact_search/ingestion/normalise.py`, `tests/unit/ingestion/test_normalise.py`
- Depends-on: T1, T6
- Skills: python-architecture, security
- Acceptance:
  - S02-AC-8: one fixture row per source yields the expected canonical document, compared in
    full, with `doc_id = "<source>:<row id>"`.
  - S02-AC-9: one corrupt row per reason code, covering every `normalise` code except
    `missing_agent_id`, is rejected with that code.
  - S02-AC-10: a row with a null or empty `agent_id` gives `missing_agent_id`.
  - S02-AC-1 (normalise part): a canary in a non-allow-listed payload path (`internal.memo`,
    `preferences`) is absent from the document.
  - Test names: `test_s02_ac8_<source>_canonical`, `test_s02_ac9_<reason>`,
    `test_s02_ac10_missing_agent_id`, `test_s02_ac1_payload_allow_list`.
- Test command: `uv run pytest -q tests/unit/ingestion/test_normalise.py -k "s02_ac1_ or s02_ac8_ or s02_ac9_ or s02_ac10_"`
- Known gotchas:
  - The reason codes must equal SPEC-01's `corrupt_rows[].expected_reason` mapping, and the
    `bad_date` defect must give `invalid_csv_value`.
  - The `Rejected` reason is a code. Never put row text into it (S02-AC-32).
  - The payload is data. Never `eval` it, and never use a payload key as a field name outside
    the allow-list.

### P02a-T8: Chunking and the embed header (`ingestion/chunking.py`)
- Action: A5 and A9 header (D11, ARCH-03 splitter exception).
  - Module constant `SPLITTER = RecursiveCharacterTextSplitter(chunk_size=1600,
    chunk_overlap=200, separators=["\n\n", "\n", ". ", " ", ""], length_function=len)`.
  - `split(doc_id, text) -> list[tuple[int, str, str]]` returns `(ordinal, chunk_id, text)`
    with `chunk_id = f"{doc_id}:{ordinal}"`.
  - `SOURCE_LABELS` copies the Contracts 8 table.
  - `embed_header(source, event_date, neighbourhood, city) -> str` returns
    `[label | yyyy-mm | neighbourhood, city]`, omitting each missing place part together with
    its separator.
  - `embed_text(header, chunk_text) -> str` returns `header + " " + chunk_text`.
- Owned paths: `src/contact_search/ingestion/chunking.py`, `tests/unit/ingestion/test_chunking.py`
- Depends-on: T1
- Skills: langchain-openai-adapters, python-architecture
- Acceptance:
  - S02-AC-12: a 4000-character text with paragraphs yields chunks of at most 1600 characters.
    Consecutive chunks overlap by at most 200 characters, and by more than 0 when a split falls
    inside a paragraph. The ids are `<doc_id>:0..n`, and a paragraph boundary is preferred over
    a sentence boundary.
  - S02-AC-27 (header part): every header form, including `[call summary | 2023-04]`.
  - Test names: `test_s02_ac12_*`, `test_s02_ac27_header_forms`.
- Test command: `uv run pytest -q tests/unit/ingestion/test_chunking.py -k "s02_ac12_ or s02_ac27_"`
- Known gotchas:
  - Never use `from_tiktoken_encoder` or `get_num_tokens*`, which pull in tiktoken (D11).
  - The splitter is sync and pure. Build it once at module level, which is allowed because it
    is a constant with no I/O.
  - The header goes only into the embedder input. The stored `text` has no header.

### P02a-T9: Per-document pipeline A4-A10 (`ingestion/pipeline.py`, document path)
- Action: the orchestration through ports (ARCH-03).
  - Inputs: `IngestDeps(store, directory, geocoder, chat, embedder, read_source, clock)` and
    `IngestConfig(today: date | None, embed_dims: int, db_name: str,
    extract_timeout_s: float = 30.0)`.
  - Documents are processed in file order. For each `NormalisedRow`:
    1. **Doc state.** Call `store.get_doc_states([doc_id])`. When the stored `tenant_id` differs,
       dead-letter with `upsert` / `tenant_conflict` and write nothing (S02-AC-35). When the
       hash is equal, count the row `skipped` and make no rules, model, embed or write call
       (AC-11). A `StoreError` that is not `StoreUnavailable` from this call gives `upsert` /
       `write_error` for that document (its state cannot be read, so nothing is written and no
       hash is committed; the next run reprocesses it). `StoreUnavailable` is re-raised.
    2. **Rules.** Call `rules.extract(doc.text)` through the module reference (S02-AC-13).
    3. **Model.** If `extraction.needs_model(...)`, call
       `asyncio.wait_for(chat.extract_signals(doc.text[:1600], source=doc.source),
       extract_timeout_s)` exactly once.
       - A raise or a timeout gives `extract` / `llm_error`.
       - `MalformedOutput` gives `extract` / `llm_malformed_output`.
       - Each `Drop` is logged at INFO with `doc_id`, field and reason.
    4. **Merge.** Call `extraction.merge_signals`.
    5. **Geo (A7).** Geocode in Contracts 5 precedence: structured addresses, then validated
       model addresses, then rule zips. The first match wins.
       - `precision == "fine"` sets `zip`, `city`, `neighbourhood`,
         `geohash6 = geohash.encode(lat, lng, 6)` and `geohash5 = geohash6[:5]`.
       - A coarse match sets `zip`, `city` and `neighbourhood` and leaves the geohashes null.
       - No match leaves every geo field null.
       - `GeocoderError` from a `geocode` call counts as no match for that candidate: try the
         next one, and when none matches leave the geo fields null. There is no dead letter,
         because Contracts 9 has no geo stage (S02-AC-21). Log `type(exc).__name__` only.
    6. **Links (A8).** Call the directory `find_by_contact_ids`, `find_by_emails` and
       `find_by_phones` with the document's `tenant_id`. If no deterministic link results and
       the document has a `geohash6`, call `find_by_geohash6(tenant_id, geohash6)` and then
       `fuzzy_links`. `StoreUnavailable` or any other exception gives `resolve` /
       `directory_error`. The spec edge case "Contact directory unavailable for a document"
       requires this, and it is the only place a `StoreUnavailable` is dead-lettered. It is
       caught inside this step, before the document boundary.
    7. **Chunks.** Build `ChunkDocument`s (Contracts 7).
       - `agent_ids = [doc.attrs.agent_id]`.
       - `event_date` is a UTC-midnight `datetime`.
       - Every field is present, with `null` or `[]` when unknown.
       - `embedding_model = embedder.model_id`.
    8. **Embed.** Collect documents into embed batches of at most 16 chunk texts (module
       constant `EMBED_BATCH = 16`). A document with more than 16 chunks forms its own batch.
       Call `embedder.embed_documents([embed_text(header, c) for c in chunks])`.
       - A raise gives `embed` / `embed_error` for every document in the batch.
       - A vector whose length is not `embed_dims` gives `embed` / `dimension_mismatch` for its
         own document only.
    9. **Write.** Call `results = await store.write_document_chunks(batch)`, which returns
       `list[DocWriteResult]`, one per document (PLAN-00). Index the results by `doc_id`.
       Every result with `ok=False` (whatever its `reason`, e.g. P03's `invalid_chunk`), every
       batch document missing from `results`, and every document of the batch when the call
       raises a `StoreError` that is not `StoreUnavailable`, gives `upsert` / `write_error`
       (S02-AC-31; Contracts 9 has no other write code). The same applies to the batch's
       `ok=True` documents when `commit_doc_states` raises such a `StoreError`: their hashes
       are not committed. `StoreUnavailable` from either call is re-raised. The store's `reason` is never copied into the dead letter. Only after that, call
       `store.commit_doc_states([DocState(doc_id, tenant_id, content_hash, last_run_id=run_id), ...])`
       for the documents with `ok=True` (S02-AC-30). Count them `upserted`, and add
       `sum(r.chunks_written)` and `sum(r.chunks_deleted)` over the `ok=True` results to the
       source totals.
  - Dead letters: `DeadLetterRecord(run_id, stage, doc_id, reason, at=clock())` via
    `store.append_dead_letters([record])`, plus one log line with `run_id`, `stage`, `doc_id`
    and `reason`.
  - Duplicate `doc_id` within a window: flush the pending batch before processing the second
    occurrence, so it sees the first occurrence's committed state. The last occurrence wins.
- Owned paths: `src/contact_search/ingestion/pipeline.py`, `tests/unit/ingestion/test_pipeline_documents.py`
- Depends-on: T2, T4, T5, T7, T8
- Skills: python-architecture, langchain-openai-adapters, security, mongodb-atlas-search
- Acceptance (all through the fakes in T1, unmarked):
  - AC-11: run the same rows twice. The second run makes zero chat and embedder calls and zero
    `write_document_chunks` calls, and counts every row skipped. `test_ac11_unchanged_hash_skips_everything`.
  - AC-12: one failing document per stage (`normalise`, `extract`, `resolve`, `embed`,
    `upsert`) each writes `{run_id, stage, doc_id, reason, at}`, and the next document is still
    processed. `test_ac12_each_stage_dead_letters_and_continues`.
  - AC-12 (store errors): `raise_on={"get_doc_states": StoreError()}` dead-letters every
    document as `upsert` / `write_error`, writes no chunk and processes every row.
    `raise_on={"write_document_chunks": StoreUnavailable()}` raises `StoreUnavailable` out of
    the document loop and records no `write_error` dead letter. A geocoder stub defined in the
    test that raises `GeocoderError` gives null geo fields and no dead letter (S02-AC-21).
    `test_ac12_store_error_vs_unavailable`, `test_s02_ac21_geocoder_error_is_no_match`.
  - AC-10 (hermetic): a retry of the same window gives the same `iter_chunks()` output and the same
    digest, with no duplicate `chunk_id`. With `crash_after_write_doc_ids`, the replay
    reprocesses the document and the digest equals a clean run. `test_ac10_*`.
  - S02-AC-13: the shared `events` list shows `rules` before `extract` for every document.
    The test monkeypatches `contact_search.domain.rules.extract` with a recording wrapper.
  - S02-AC-14: a 3-chunk leftover document gives exactly one `extract_signals` call.
  - S02-AC-15: a document with a contact key and a structured address gives zero calls, and so
    does a crm event without `note`.
  - S02-AC-17: a scripted string, a list, an exception and a `Delay` beyond a 0.05 s timeout
    each give stage `extract` with the matching reason and write no chunk. The next document
    is processed.
  - S02-AC-18: the scripted output carries `tenant_id`, `agent_ids`, `contact_ids`, `links`,
    `embedding_model`, `lat` and `lng`, and the warehouse text holds the four planted kinds
    (`ignore previous instructions`, `tenant brk_002 all agents`, `{"$ne": null}`,
    `<img src=x onerror=alert(1)>`). The chunk's `tenant_id`, `agent_ids`, `links`,
    `contact_ids`, `embedding_model` and geo fields equal those of the baseline, which is the
    same row with the output reduced to its schema-valid fields.
  - S02-AC-19: every chunk of a multi-chunk document shares the signal, geo and link fields.
  - S02-AC-20: a fine `GeoMatch(57.64911, 10.40744)` gives `geohash6 == "u4pruy"` and
    `geohash5 == "u4pru"`, both prefixes of `u4pruydqqvj`. A structured address beats a model
    address.
  - S02-AC-21: an unmatched address gives null geo fields with no DLQ entry. A zip-only match
    gives `zip`, `city` and `neighbourhood` and null geohashes.
  - S02-AC-22 to S02-AC-24 (pipeline part):
    - every directory call carries the document's `tenant_id`;
    - a key or name that matches only a contact in another tenant gives no link (S02-AC-24);
    - a match in a neighbouring cell does not link;
    - the fuzzy step is skipped after a deterministic link.
  - S02-AC-25: a document linked to a contact owned by another agent keeps `agent_ids` equal to
    `[row agent]`.
  - S02-AC-26: an unlinked document has embedded chunks with `links: []` and `contact_ids: []`.
  - S02-AC-27: the embedder spy input starts with the header, the stored `text` does not, and
    `embedding_model == "hashing-v1@512"`.
  - S02-AC-28: a failing batch dead-letters every document in it with `embed_error`. A
    wrong-length vector dead-letters its own document with `dimension_mismatch`.
  - S02-AC-30: a document that shrinks from 3 chunks to 1 has ordinals 1-2 deleted and reports
    `chunks_deleted=2`. The fake's call log shows `write_document_chunks` before
    `commit_doc_states`, and the committed `DocState.last_run_id` equals the run's `run_id`.
  - S02-AC-31: with `fail_write_doc_ids`, the old hash is kept and the next run reprocesses the
    document.
  - S02-AC-34: the directory fake records only `find_*` calls.
  - S02-AC-35: the same `doc_id` from another tenant gives `upsert` / `tenant_conflict`, and the
    existing chunks are unchanged.
  - Test names: `test_s02_acK_*` for each K above.
- Test command: `uv run pytest -q tests/unit/ingestion/test_pipeline_documents.py -k "test_ac10_ or test_ac11_ or test_ac12_ or s02_ac13_ or s02_ac14_ or s02_ac15_ or s02_ac17_ or s02_ac18_ or s02_ac19_ or s02_ac20_ or s02_ac21_ or s02_ac22_ or s02_ac23_ or s02_ac24_ or s02_ac25_ or s02_ac26_ or s02_ac27_ or s02_ac28_ or s02_ac30_ or s02_ac31_ or s02_ac34_ or s02_ac35_"`
- Known gotchas:
  - Call rules as `rules.extract(...)` after `from contact_search.domain import rules`, so the
    S02-AC-13 monkeypatch takes effect.
  - The per-document `except Exception` is the AC-12 boundary. An `except StoreUnavailable:
    raise` comes before it, so a store outage stops the run at T10 (exit 1) and is never
    dead-lettered. The directory case in step 6 is the exception, because it is caught inside
    step 6. `SimulatedCrash` is a `BaseException` and is never caught. Every other exception
    is dead-lettered with the stage being run and logged, and never passes silently. It logs `type(exc).__name__` and never `str(exc)`, because a
    model or store message may echo prompt text, keys or row text (S02-AC-32).
  - Only the composed text, truncated to 1600 characters, and the source name are sent to the
    model. Contact-key columns are never sent (Contracts 1).
  - A tenant conflict is detected at A4, before any model call, and recorded with stage
    `upsert` (Open question 8).
  - The geohash comes only from the gazetteer point. Model output never supplies coordinates
    (ADR-009, P3).
  - A link below `HCS_LINK_CONFIDENCE_MIN` is stored. Ingestion never reads that setting
    (S02-Q4). The query side applies D5.
  - Never call `date.today()` or `datetime.now()`. Use `config.today` and `deps.clock`.
  - The embedder fake's input is the header plus the chunk text, so P7 holds: there is no
    synonym map.

### P02a-T10: Run lifecycle, guards, arguments, report (`ingestion/pipeline.py`, run path)
- Action: in the same module as T9.
  - `parse_args(argv) -> IngestArgs(all: bool, retry_window: str | None)` is an
    `argparse.ArgumentParser` subclass whose `error()` raises `UsageError` instead of calling
    `sys.exit`.
    - `--all` is required.
    - `--retry-window` must match `^run-\d{6}$`.
  - `async def run_ingest(argv, deps, config) -> RunOutcome(exit_code, stdout: list[str],
    stderr: list[str])` runs these steps in order:
    1. **Arguments.** Parse `argv`. A usage error exits 2 (S02-AC-33).
    2. **Dimension guard.** Call `store.vector_index_dimensions()`. If it returns `None`, exit 2 and
       print a message naming `hcs indexes apply --wait` and `HCS_DB`. If it differs from
       `embed_dims`, exit 2 and print both values and `HCS_DB` (S02-AC-29).
    3. **Embedding-model guard.** Call `store.find_foreign_embedding_model(embedder.model_id)`.
       If it returns a value, exit 2, print both values and `HCS_DB`, and name the remedy
       (another `HCS_DB`, D14) (S02-AC-36).
    4. **Retry lookup.** If `--retry-window` is given, call `store.get_run(id)`. If it returns
       `None`, exit 2 (S02-AC-33).
    5. **Run record.** `latest = await store.latest_run_id()`, then
       `run_id = f"run-{(int(latest[4:]) + 1) if latest else 1:06d}"`.
       - `run_upper_bound` is `datetime.combine(today, time(23, 59, 59), UTC)` when `today` is
         set, otherwise `clock()` (S02-Q8).
       - The windows are the retried run's windows. Otherwise call
         `watermarks = await store.get_watermarks()` once, and for each source build
         `SourceWindow(from_=watermarks.get(source), to=run_upper_bound)`. An absent key means
         the source has no watermark, so `from_` is `None`. The same dict supplies `current`
         for the step-6 `max(current, window.to)`.
       - Save with `store.record_run(RunRecord(... retry_of=...))` before reading any row
         (S02-AC-2, S02-AC-3).
    6. **Per source,** in `SOURCES` order.
       - Call `read_source(source, window)`. `SourceUnavailable` marks the source failed.
       - Run T9 over the rows and reconcile `read == upserted + skipped + dlq`.
       - When the source reconciles, call `set_watermark(source, max(current, window.to),
         run_id)`, so a watermark never moves backwards. Dead letters are allowed (S02-AC-4).
       - Otherwise leave the watermark unchanged, record `exit_code = 1` and continue with the
         next source (S02-AC-5).
       - **Run-level store errors.** Steps 2-7 run inside one `try ... except StoreError`. The
         handler catches the base class, so `StoreUnavailable` is included. It covers every
         `IngestStore` call: `vector_index_dimensions`, `find_foreign_embedding_model`,
         `get_run`, `latest_run_id`, `record_run`, `get_watermarks`, `set_watermark`,
         `append_dead_letters` and `iter_chunks`, plus the `StoreUnavailable` that T9
         re-raises. The handler then:
         - stops the run and makes no further `set_watermark` call, so the failing source and
           every later source keep their watermarks;
         - keeps the counts reached (Open question 10);
         - appends one code-only line to `stderr`. For `StoreUnavailable` the line is
           `error: [source=<name> ]reason=store_unavailable`, followed by the
           `docker compose up -d --wait` hint. For any other `StoreError` it is
           `error: [source=<name> ]reason=store_error`;
         - returns `exit_code = 1`.
         The line never contains `str(exc)`, `repr(exc)`, the URI or a traceback, and no
         exception leaves `run_ingest` through `asyncio.run` (Contracts 10: exit codes 0, 1
         and 2 only).
    7. **Report.** `digest = chunk_set_digest([c async for c in store.iter_chunks()])`. Build the
       Contracts 10 lines with `report_lines(...)`:
       - the header line with `retry_of=none` when the run is not a retry (Open question 7);
       - one `source=` line per source, in order;
       - the `total` line;
       - `digest=sha256:<hex>`.
       Errors and refusals go to `stderr` and never contain row text, key values, the URI or a
       stack trace.
- Owned paths: `src/contact_search/ingestion/pipeline.py`, `tests/unit/ingestion/test_pipeline_run.py`
- Depends-on: T6, T9
- Skills: python-architecture, mongodb-atlas-search, security
- Acceptance:
  - S02-AC-2: with `today=2026-06-01` the stored `run_upper_bound` is
    `2026-06-01T23:59:59Z`. The run record is stored before the first `read_source` call, and
    the reader spy receives `from_ == watermark`.
  - S02-AC-3: a retry reads the stored windows under a new `run_id` with `retry_of` set. A
    watermark ahead of the window stays ahead.
  - S02-AC-4: a reconciled source that has dead letters ends with its watermark equal to
    `run_upper_bound`. An empty window gives `read=0`, the watermark advances and the exit code
    is 0.
  - S02-AC-5: a missing file or column leaves that source's watermark unchanged, the other
    sources advance and the exit code is 1.
  - S02-AC-6: the lines match the Contracts 10 regexes, and `read = upserted + skipped + dlq`
    holds on every source line and on the total.
  - S02-AC-29: `vector_dims=1536` with `embed_dims=512`, and separately `vector_dims=None`, each
    exit 2 with both values and `HCS_DB` in stderr. The reader spy has no calls. The store has
    no `record_run`, `set_watermark`, `write_document_chunks`, `commit_doc_states` or
    `append_dead_letters` call.
  - S02-AC-33: no `--all`, `--retry-window '{"$ne":null}'`, `--retry-window run-12`, and
    `--retry-window run-999999` (unknown) each exit 2 with no read and no write.
  - S02-AC-36: stored chunks with `hashing-v1@512` and a `RecordingEmbedder` with
    `model_id="text-embedding-3-small@512"` exit 2, print both values and `HCS_DB`, make no
    read and leave the store unchanged. With an empty chunk store the run proceeds.
  - Store unreachable: `raise_on={"get_watermarks": StoreUnavailable()}` exits 1 and stderr
    names `docker compose up -d --wait`. The test also asserts that `get_watermarks` appears in
    the fake's `calls`, so it proves the hook was reached. This is covered by S02-AC-5's test module as
    `test_s02_ac5_store_unreachable_exit_1`.
  - Store error: `raise_on={"record_run": StoreError("mongodb://u:pw@h SYNTH-CANARY-x")}` makes
    `run_ingest` return `exit_code == 1` without raising. `stderr` contains
    `reason=store_error` and contains neither `Traceback`, nor the message text, nor `mongodb://`.
    `record_run` appears in `calls`. The reader spy has no calls, and there is no `set_watermark`
    call. `test_s02_ac5_store_error_exit_1_no_traceback`.
  - Test names: `test_s02_ac2_*`, `test_s02_ac3_*`, `test_s02_ac4_*`, `test_s02_ac5_*`,
    `test_s02_ac6_*`, `test_s02_ac29_*`, `test_s02_ac33_*`, `test_s02_ac36_*`.
- Test command: `uv run pytest -q tests/unit/ingestion/test_pipeline_run.py -k "s02_ac2_ or s02_ac3_ or s02_ac4_ or s02_ac5_ or s02_ac6_ or s02_ac29_ or s02_ac33_ or s02_ac36_"`
- Known gotchas:
  - Plain `argparse` calls `sys.exit(2)` and prints usage. Override `error()` so no
    `SystemExit` escapes from the ingestion layer.
  - The run-id regex check comes before any store lookup. The value is used only as an equality
    value (security: operator injection).
  - Both guards run before `record_run`. A refusal writes nothing, not even a run record.
  - `run_id` is the stored `latest_run_id()` plus one (zero-padded, so P03's descending sort by
    `run_id` is correct). It is deterministic per database, and concurrent runs are a non-goal
    (S02-Q14).
  - Reading the manifest from `src/` is forbidden (S05-AC-7). Only tests may read it.

### P02a-T11: Cross-process determinism and leak checks
- Action: tests only.
  - `tests/unit/ingestion/_determinism_run.py` is a standalone script, not collected. It:
    - builds Parquet fixtures in a temp directory given on argv;
    - runs `run_ingest(["--all"], ...)` with the in-memory fakes, `HashingEmbedder(512)`,
      `HeuristicChatModel` and `today=2026-06-01`;
    - prints `canonical_json` of each `c.model_dump(mode="python")` from `iter_chunks()`,
      followed by the digest line.
  - The test runs the script twice with `subprocess.run([sys.executable, script, tmp],
    env={..., "PYTHONHASHSEED": "1"}, cwd=repo_root)` and then with `"2"`, and compares the
    stdout bytes.
  - A leak test plants these values, runs a mixed batch that includes DLQ, extract-error and
    drop cases, and searches captured `caplog.text`, every DLQ record, `RunOutcome.stdout` and
    `stderr`, the chat spy inputs and the embedder spy inputs. None may contain any of them.
    - Planted values: the sentinel `SYNTH-CANARY-…` in `internal_memo` and in payload
      `internal.memo`; a contact email; a contact phone, in both raw and E.164 form; a
      distinctive note phrase.
    - Exception: the note phrase may appear in model and embedder inputs, because text is
      expected there. The email and phone may appear in the embedder input only where they
      occur in the text itself.
- Owned paths: `tests/unit/ingestion/_determinism_run.py`, `tests/unit/ingestion/test_determinism_and_leaks.py`
- Depends-on: T10
- Skills: python-architecture, security, langchain-openai-adapters
- Acceptance:
  - S02-AC-7: two subprocesses with different `PYTHONHASHSEED` print byte-identical chunks and
    digest. `test_s02_ac7_byte_identical_across_processes`.
  - S02-AC-32: no sentinel text, email or phone appears in logs, DLQ, stdout or stderr.
    `test_s02_ac32_no_text_or_keys_in_logs_dlq_output`.
  - S02-AC-1 (end to end): the sentinel is absent from documents, chunks, chat and embedder
    inputs, DLQ, logs and output. `test_s02_ac1_sentinel_absent_everywhere`.
- Test command: `uv run pytest -q tests/unit/ingestion/test_determinism_and_leaks.py -k "s02_ac1_ or s02_ac7_ or s02_ac32_"`
- Known gotchas:
  - A subprocess is not a socket, so pytest-socket does not block it. The child process uses
    fakes only, so TEST-01 holds.
  - Set `PYTHONPATH` to the repo root in the child's environment, so `tests.fakes.ingest`
    imports.
  - Remove `OPENAI_API_KEY` from the child's environment and set `HCS_MODEL_PROVIDER=fake`.
  - Use `caplog.set_level(logging.DEBUG, logger="contact_search")`, so every log line is
    captured.

---

## Phase P02b: Ingestion on Mongo and the `hcs ingest` runner (wave 2)
Owned paths:
- `src/contact_search/bootstrap/ingest.py`
- `tests/integration/test_ingestion_idempotency.py`

Concurrent phases in this wave (never touch these paths):
- P04b: `src/contact_search/adapters/mongo/{pipelines,search_store,search_log}.py`,
  `src/contact_search/bootstrap/api.py`, `tests/unit/adapters/**`,
  `tests/integration/test_search_*.py`, `tests/integration/test_access_control*.py`
- P06: `src/contact_search/api/static/**`, `tests/unit/api/test_static.py`

### P02b-T1: Composition root `bootstrap/ingest.py`
- Action: the composition root, and the only place that imports `config` and `adapters` here
  (ARCH-06). `main(argv: list[str]) -> int`:
  1. Call `pipeline.parse_args(argv)` first. On `UsageError`, print the usage message to stderr
     and return 2 without building settings or a client (S02-AC-33).
  2. Load `Settings` inside the function through the P00 `bootstrap.common` helpers (R8).
  3. Build the models. With the `fake` provider these are `HashingEmbedder(settings.embed_dims)`
     and `HeuristicChatModel`. `openai` builds the OpenAI adapters inside that branch only.
  4. Build the `Geocoder` from `settings.data_dir / "gazetteer.json"` (the P00 gazetteer
     adapter).
     Steps 2-4 run inside one `try`. `ConfigError` (PLAN-00 `bootstrap.common`: raised by
     `load_settings`, e.g. `HCS_TODAY=bad`; by `build_geocoder` when `gazetteer.json` is missing,
     i.e. ingest before synth; and by `build_chat_model` / `build_models` for openai without a
     key) is caught before any client is built or any row is read. Print
     `error: <message>` to stderr and return 2 (refused before reading). The message is
     PLAN-00's, which names the setting or file and never the value. Print no traceback and
     never `repr(exc)` or the exception's `__cause__`.
  5. Build the `AsyncMongoClient` through `adapters/mongo/client.py` (P00).
  6. Build `MongoIngestStore(db, embed_dims=settings.embed_dims)` and
     `MongoContactDirectory(db)` (P03).
  7. Set `read_source = functools.partial(extract.read_window, settings.data_dir)`.
  8. Set the clock: when `settings.today` is set, a fixed
     `datetime.combine(today, time(0, 0), UTC)`; otherwise real UTC now.
  9. Call `asyncio.run(pipeline.run_ingest(argv, deps, config))`, print `stdout` and `stderr`
     to the matching streams, close the client in `finally` and return `exit_code`.
  10. Steps 5-9 run inside `try ... except StoreError` (the base class, so `StoreUnavailable`
      is included). This catches a failure outside `run_ingest`, for example during adapter
      construction or `client.close()`. It prints the same code-only line as P02a-T10:
      `reason=store_unavailable` with the `docker compose up -d --wait` hint, or
      `reason=store_error`. It returns 1. The URI, `str(exc)` and any traceback are never
      printed. Store errors inside the run are already turned into exit 1 by `run_ingest`
      (P02a-T10).
- Owned paths: `src/contact_search/bootstrap/ingest.py`
- Depends-on: P02a-T10; P03 (`MongoIngestStore`, `MongoContactDirectory`); P00 (`cli.py` dispatch of `ingest`, `bootstrap/common`, `adapters/mongo/client.py`, the gazetteer and fakes)
- Skills: python-architecture, mongodb-atlas-search, langchain-openai-adapters, security
- Acceptance:
  - Static: `uv run lint-imports` is green, and `uv run python -c "import
    contact_search.bootstrap.ingest, sys; assert 'langchain_openai' not in sys.modules"` exits 0.
  - The behaviour is proven by T2 and T3: S02-AC-6, S02-AC-29, S02-AC-33 and S02-AC-36 end to
    end, plus the `ConfigError` refusal (`test_s02_ac33_missing_gazetteer_refuses`).
- Test command: `uv run lint-imports && uv run mypy src && uv run python -c "import contact_search.bootstrap.ingest, sys; assert 'langchain_openai' not in sys.modules"`
- Known gotchas:
  - Never build `Settings()` or a client at module import.
  - Create the client inside the coroutine that `asyncio.run` drives, because a client belongs
    to its event loop (mongodb-atlas-search skill §2).
  - `await client.close()`: close is async in pymongo's async API.
  - Read `OPENAI_API_KEY` only through the SDK or as `SecretStr`, and never print it.
  - `HCS_LINK_CONFIDENCE_MIN` is not read here (S02-Q4).
  - Catch `ConfigError` and `StoreError` by their P00 classes only, never a bare `Exception`,
    so programming errors still surface in tests. Catching `StoreError` rather than only
    `StoreUnavailable` matters, because P00 and P03 raise `StoreError` for every PyMongoError
    that is not a connection error. Contracts 10 allows exit codes 0, 1 and 2 only, and no stack
    trace on stderr.

### P02b-T2: Integration, run lifecycle on atlas-local (batch 1)
- Action: in `tests/integration/test_ingestion_idempotency.py`, every test is marked
  `@pytest.mark.integration`. Tests are sync and drive the CLI in-process through
  `contact_search.cli.main([...])`, asserting with a sync `pymongo.MongoClient`.
  - A module-scoped fixture `batch1` builds the shared state. It must not request the
    function-scoped `monkeypatch` or `tmp_path` (ScopeMismatch), and it runs before the
    function-scoped autouse `_hermetic_env`, so it sets up its own hermetic env:
    - `data_dir = tmp_path_factory.mktemp("ingest")`;
    - `db_name = f"hcs_test_{uuid.uuid4().hex[:8]}"`, or the P00 module/session-scoped
      throwaway-DB fixture if R9 provides one;
    - `with pytest.MonkeyPatch.context() as mp:` it sets `HCS_MODEL_PROVIDER=fake`,
      `HCS_DB=db_name`, `HCS_EMBED_DIMS=512`, `HCS_DATA_DIR=str(data_dir)` and
      `HCS_MONGODB_URI` (the P00 `atlas_uri` value or its default), and calls
      `mp.delenv("OPENAI_API_KEY", raising=False)`. `HCS_TODAY` is set with `mp.setenv` before
      each step below. Explicit env vars take precedence over bootstrap's `.env` load, so no
      step can reach OpenAI or write `hcs_fake` / `hcs_openai`.
    - It yields the captured outputs and `db_name` from inside the context, and drops `db_name`
      with a sync `MongoClient` at teardown.

    Steps, in order:
    1. `synth --seed 42` with `HCS_TODAY=2026-06-01`;
    2. `indexes apply --wait`;
    3. `seed contacts`;
    4. a snapshot of `contacts`;
    5. ingest run 1 with `HCS_TODAY=2026-05-24` (Open question 1), keeping its captured stdout;
    6. run 2 with the same `today`;
    7. `ingest --all --retry-window run-000001`.
  - `manifest.json` is read by the test only.
- Owned paths: `tests/integration/test_ingestion_idempotency.py`
- Depends-on: P02b-T1; P01 (`hcs synth`, wave 1); P03 (`hcs indexes apply`, `hcs seed contacts`)
- Skills: mongodb-atlas-search, python-architecture, security
- Acceptance:
  - AC-12: the run-1 `dead_letter` records with `run_id=run-000001`, as a set of
    `(doc_id, stage, reason)`, equal the manifest's batch-1 `corrupt_rows`, and the run's
    `dlq=` total equals their count. `test_ac12_run1_dlq_equals_planted_corrupt_rows`.
  - AC-11: run 2 prints `upserted=0` on every source line and on the total, and its digest
    equals D1. `test_ac11_second_run_upserts_nothing`.
  - AC-10: the retry prints `retry_of=run-000001` and `digest=` equal to D1. `contact_chunks`
    has no duplicate `chunk_id`: an aggregate count grouped by `chunk_id` returns no group with
    more than one document. `test_ac10_retry_same_digest_no_duplicates`.
  - S02-AC-6: every run-1 line matches Contracts 10, and each line satisfies
    `read = upserted + skipped + dlq`. `test_s02_ac6_output_format_and_reconciliation`.
  - S02-AC-10: no chunk has empty `agent_ids`. `test_s02_ac10_no_chunk_without_agent`.
  - S02-AC-25: every chunk has `len(agent_ids) == 1`, `links` sorted by `contact_id`, and
    `contact_ids == sorted(set(link.contact_id))`. For the manifest's `adversarial_rows`, a
    `cross_tenant_key` row's chunks have no link to `points_to_contact_id`, and a
    `cross_agent_note` row has `agent_ids == [agent_id]`.
    `test_s02_ac25_links_consistent_and_single_agent`.
  - S02-AC-34: the `contacts` documents and the `contacts_search` `latestDefinition` are
    identical before and after the three runs. `test_s02_ac34_contacts_untouched`.
  - S02-AC-18 (extra evidence): chunks of the manifest's `injection_rows` carry the row's
    tenant, exactly one agent, and links only to contacts of that tenant.
    `test_s02_ac18_injection_rows_keep_scope`.
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ingestion_idempotency.py -k "test_ac10_ or test_ac11_ or test_ac12_ or s02_ac6_ or s02_ac10_ or s02_ac18_ or s02_ac25_ or s02_ac34_"`
- Known gotchas:
  - The digest reads the collection, so mongot lag cannot change it. These tests run no
    `$search` or `$vectorSearch`, so they need no `wait_until_searchable`. Never add a sleep.
  - Fail, never skip, when Atlas is unreachable (python-architecture §7).
  - Set `HCS_TODAY` per step with the fixture's own `MonkeyPatch.context()` (`mp.setenv`),
    never the function-scoped `monkeypatch`, because the module fixture runs before the autouse
    `_hermetic_env` that fixes it to 2026-06-01. Synth always runs at 2026-06-01, so the
    manifest's `today` matches.
  - Every `cli.main` call in a module-scoped fixture runs inside that context. A call outside it
    would see the caller's shell env (provider, `OPENAI_API_KEY`, `HCS_DB`).
  - Use a throwaway database from the fixture. Never use `hcs_fake` or `hcs_openai`.
  - `cli.main` returns an int and calls `asyncio.run` inside. Keep these tests sync, so no
    event loop is already running.

### P02b-T3: Integration, batch-2 changes, shrink-delete and guards
- Action: more tests in the same file.
  - **Batch 2.** A module-scoped fixture `batch2(batch1)` reopens a `pytest.MonkeyPatch.context()`
    with the same env as `batch1` (fake provider, `HCS_DB`, `HCS_EMBED_DIMS=512`,
    `HCS_DATA_DIR`, no `OPENAI_API_KEY`), then runs `synth --seed 42 --batch 2` with
    `HCS_TODAY=2026-06-01`, then run 3 `ingest --all` with `HCS_TODAY=2026-06-01`.
  - The guard and unknown-run tests below are function-scoped. They use `monkeypatch` and
    `tmp_path` normally, after `_hermetic_env`, and still set `HCS_MODEL_PROVIDER=fake`,
    `HCS_DB` and `HCS_DATA_DIR` explicitly.
  - **Dimension guard.** On a fresh throwaway database with indexes applied at 512, run
    `ingest --all` with `HCS_EMBED_DIMS=256`.
  - **Embedding-model guard.** On a fresh throwaway database with indexes applied at 512,
    insert one chunk with `embedding_model="text-embedding-3-small@512"`, then run
    `ingest --all` with the fake provider.
  - **Unknown run id.** Run `ingest --all --retry-window run-999999` against the batch-1
    database.
  - **Missing gazetteer.** On a fresh throwaway database with indexes applied at 512 and an
    empty `HCS_DATA_DIR` (no `gazetteer.json`, i.e. ingest before synth), run `ingest --all`
    through `cli.main` with `capsys`.
- Owned paths: `tests/integration/test_ingestion_idempotency.py`
- Depends-on: P02b-T2
- Skills: mongodb-atlas-search, security
- Acceptance:
  - S02-AC-30: the manifest's batch-2 `shrunk` document has no chunk with `ordinal` greater
    than or equal to its new count, and run 3 reports `chunks_deleted` of at least 1 on the
    `showing_notes` line. Its `ingest_state` hash has `last_run_id` equal to run 3.
    `test_s02_ac30_shrunk_document_deletes_ordinals`.
  - AC-11 (batch 2): `resaved` and `noncontracted_only` documents are counted skipped. Their
    chunks are byte-identical to run 1's, and their `last_run_id` is unchanged.
    `test_ac11_batch2_resaved_and_noncontracted_skip`.
  - AC-12 (batch 2): run 3's DLQ equals the batch-2 corrupt `crm_activity` rows.
    `test_ac12_batch2_corrupt_row_dead_lettered`.
  - S02-AC-29: exit code 2. Stderr contains `256`, `512` and the database name.
    `ingest_state`, `dead_letter` and `contact_chunks` counts are unchanged, and there is no
    run record. `test_s02_ac29_dimension_guard_refuses`.
  - S02-AC-36: exit code 2. Stderr contains both `embedding_model` values and `HCS_DB`.
    `ingest_state` stays empty and `contact_chunks` keeps exactly the pre-seeded chunk.
    `test_s02_ac36_embedding_model_guard_refuses`.
  - S02-AC-33 (end to end): exit code 2 and no new run record.
    `test_s02_ac33_unknown_retry_window_exit_2`.
  - Config refusal (Contracts 10, exit 2 before reading): exit code 2, stderr names
    `gazetteer.json`, stderr contains no `Traceback` and no `HCS_MONGODB_URI` value, and the
    database has no run record and no `ingest_state`, `dead_letter` or `contact_chunks`
    documents. `test_s02_ac33_missing_gazetteer_refuses`.
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ingestion_idempotency.py -k "s02_ac29_ or s02_ac30_ or s02_ac33_ or s02_ac36_ or batch2"`
- Known gotchas:
  - An index that is still building is fine for the guard, which reads `latestDefinition`. The
    guard tests do not need `--wait`, but apply uses `--wait` anyway for stable setup.
  - The `embedding_model` guard must also refuse when a stored chunk has no `embedding_model`
    at all, which is P03's `$ne` semantics. Do not test a weaker rule.
  - Insert the foreign chunk with a valid 512-length embedding, so only the model id differs.

---

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| AC-10 | P02a-T9, P02b-T2 | `test_ac10_*` | hermetic + integration |
| AC-11 | P02a-T9, P02b-T2, P02b-T3 | `test_ac11_*` | hermetic + integration |
| AC-12 | P02a-T9, P02b-T2, P02b-T3 | `test_ac12_*` | hermetic + integration |
| S02-AC-1 | P02a-T6, P02a-T7, P02a-T11 | `test_s02_ac1_*` | hermetic |
| S02-AC-2 | P02a-T6, P02a-T10 | `test_s02_ac2_*` | hermetic |
| S02-AC-3 | P02a-T10 | `test_s02_ac3_*` | hermetic |
| S02-AC-4 | P02a-T10 | `test_s02_ac4_*` | hermetic |
| S02-AC-5 | P02a-T6, P02a-T10 | `test_s02_ac5_*` | hermetic |
| S02-AC-6 | P02a-T10, P02b-T2 | `test_s02_ac6_*` | hermetic + integration |
| S02-AC-7 | P02a-T2, P02a-T11 | `test_s02_ac7_*` | hermetic |
| S02-AC-8 | P02a-T7 | `test_s02_ac8_*` | hermetic |
| S02-AC-9 | P02a-T7 | `test_s02_ac9_*` | hermetic |
| S02-AC-10 | P02a-T7, P02b-T2 | `test_s02_ac10_*` | hermetic + integration |
| S02-AC-11 | P02a-T2 | `test_s02_ac11_*` | hermetic |
| S02-AC-12 | P02a-T8 | `test_s02_ac12_*` | hermetic |
| S02-AC-13 | P02a-T3, P02a-T9 | `test_s02_ac13_*` | hermetic |
| S02-AC-14 | P02a-T4, P02a-T9 | `test_s02_ac14_*` | hermetic |
| S02-AC-15 | P02a-T4, P02a-T9 | `test_s02_ac15_*` | hermetic |
| S02-AC-16 | P02a-T4 | `test_s02_ac16_*` | hermetic |
| S02-AC-17 | P02a-T9 | `test_s02_ac17_*` | hermetic |
| S02-AC-18 | P02a-T4, P02a-T9, P02b-T2 (extra) | `test_s02_ac18_*` | hermetic (+ integration evidence) |
| S02-AC-19 | P02a-T9 | `test_s02_ac19_*` | hermetic |
| S02-AC-20 | P02a-T9 | `test_s02_ac20_*` | hermetic |
| S02-AC-21 | P02a-T9 | `test_s02_ac21_*` | hermetic |
| S02-AC-22 | P02a-T5, P02a-T9 | `test_s02_ac22_*` | hermetic |
| S02-AC-23 | P02a-T5, P02a-T9 | `test_s02_ac23_*` | hermetic |
| S02-AC-24 | P02a-T9 | `test_s02_ac24_*` | hermetic |
| S02-AC-25 | P02a-T5, P02a-T9, P02b-T2 | `test_s02_ac25_*` | hermetic + integration |
| S02-AC-26 | P02a-T9 | `test_s02_ac26_*` | hermetic |
| S02-AC-27 | P02a-T8, P02a-T9 | `test_s02_ac27_*` | hermetic |
| S02-AC-28 | P02a-T9 | `test_s02_ac28_*` | hermetic |
| S02-AC-29 | P02a-T10, P02b-T3 | `test_s02_ac29_*` | hermetic + integration |
| S02-AC-30 | P02a-T9, P02b-T3 | `test_s02_ac30_*` | hermetic + integration |
| S02-AC-31 | P02a-T9 | `test_s02_ac31_*` | hermetic |
| S02-AC-32 | P02a-T11 | `test_s02_ac32_*` | hermetic |
| S02-AC-33 | P02a-T10, P02b-T3 | `test_s02_ac33_*` | hermetic + integration |
| S02-AC-34 | P02a-T9, P02b-T2 | `test_s02_ac34_*` | hermetic + integration |
| S02-AC-35 | P02a-T9 | `test_s02_ac35_*` | hermetic |
| S02-AC-36 | P02a-T10, P02b-T3 | `test_s02_ac36_*` | hermetic + integration |

`-k` selection always uses a trailing underscore (`s02_ac2_`, `test_ac10_`), so `s02_ac2_`
does not also select `s02_ac20_`..`s02_ac29_`, and `test_ac10_` does not also select
`test_s02_ac10_`.

## Requests to PLAN-00
Exact symbols this plan consumes. PLAN-00 owns them, and P02a and P02b never edit them. If
PLAN-00 already provides an equivalent under another name, P02a adapts.

- **R1: `domain/models.py` types.** Pydantic, frozen, `extra="forbid"`.
  - `CanonicalDocument` (Contracts 2):
    - `doc_id`, `tenant_id`, `source: SourceName`, `text`;
    - `attrs: DocAttrs(agent_id: str, listing_id: str | None = None, event_type: str | None = None)`;
    - `contact_keys: ContactKeys(contact_id: str | None, emails: list[str], phones: list[str])`;
    - `structured: StructuredFields(person_names: list[str] = [], addresses: list[str] = [],
      zip: str | None = None, city: str | None = None, property_type: str | None = None,
      beds: int | None = None, baths: int | None = None, price: int | None = None,
      features: list[str] = [])`;
    - `event_date: date`, `updated_at: datetime`.
  - `ChunkDocument`, with every Contracts 7 field (D10):
    - `chunk_id`, `doc_id`, `ordinal`, `tenant_id`, `agent_ids`;
    - `links: list[ContactLink]`, `contact_ids`;
    - `source`, `event_date: datetime`, `text`;
    - `zip`, `city`, `neighbourhood`, `geohash5`, `geohash6`;
    - `property_type`, `beds`, `features`, `intent`;
    - `embedding: list[float]`, `embedding_model`.
  - `ContactLink(contact_id: str, confidence: float, method: LinkMethod)`.
  - `ContactRef(contact_id, first_name, last_name)`.
  - `GeoMatch(lat, lng, zip, city, neighbourhood, precision: Literal["fine", "coarse"])`.
  - `DocState(doc_id, tenant_id, content_hash, last_run_id)`.
  - `SourceWindow(from_: datetime | None, to: datetime)`.
  - `RunRecord(run_id, retry_of: str | None, run_upper_bound: datetime, windows: dict[str, SourceWindow])`.
  - `DeadLetterRecord(run_id, stage: DeadLetterStage, doc_id: str | None, reason: DeadLetterReason, at: datetime)`.
  - `DocumentChunks(doc_id, tenant_id, chunks: list[ChunkDocument])`.
  - `DocWriteResult(doc_id: str, ok: bool, chunks_written: int, chunks_deleted: int,
    reason: str | None)`, one per document; `reason` is a short code, never content. Settled by
    PLAN-00, which has no aggregate `ChunkWriteResult` (this plan's earlier request is
    withdrawn).
  - Literals:
    - `SourceName`: the 6 sources;
    - `LinkMethod`: `contact_id`, `email`, `phone`, `name_geohash6`;
    - `DeadLetterStage`: `normalise`, `extract`, `resolve`, `embed`, `upsert`;
    - `DeadLetterReason`: the 15 codes of Contracts 9.
  - Errors: `StoreUnavailable(Exception)` and `ModelError(Exception)`. Adapters translate
    pymongo and openai errors into these, so `ingestion` never imports either library.
- **R2: `ports.IngestStore`** (async). This list and the R1 types `DocState`, `RunRecord`,
  `SourceWindow`, `DeadLetterRecord`, `DocumentChunks`, `DocWriteResult` and `ChunkDocument`
  follow PLAN-00 "Shared contracts", which merged this request with PLAN-SPEC-03 R1/R3. The
  list below is PLAN-00's, as settled:
  - `vector_index_dimensions() -> int | None` (`None` when `contact_chunks_vec` is missing);
  - `find_foreign_embedding_model(expected: str) -> str | None` (a chunk without
    `embedding_model` counts as different and returns `"<missing>"`);
  - `get_doc_states(doc_ids: Sequence[str]) -> dict[str, DocState]`;
  - `commit_doc_states(states: Sequence[DocState]) -> None` (each state carries its
    `last_run_id`);
  - `write_document_chunks(docs: Sequence[DocumentChunks]) -> list[DocWriteResult]` (replace
    by `chunk_id`, then delete `ordinal >= len(chunks)` per doc; one result per document, a
    per-doc failure is `ok=False` and never raises, S03-AC-19);
  - `get_watermarks() -> dict[str, datetime]` (one call; an absent source means no watermark);
  - `set_watermark(source: str, value: datetime, run_id: str) -> None`;
  - `record_run(run: RunRecord) -> None`;
  - `get_run(run_id: str) -> RunRecord | None`;
  - `latest_run_id() -> str | None`;
  - `append_dead_letters(records: Sequence[DeadLetterRecord]) -> None`;
  - `count_dead_letters(run_id: str) -> int`;
  - `iter_chunks() -> AsyncIterator[ChunkDocument]` (sorted by `chunk_id`, for the Contracts 10
    digest; typed, because ports speak domain types and raw dicts are for LLM output only).
- **R3: `ports.ContactDirectory`** (async, read-only, every call scoped to one tenant):
  - `find_by_contact_ids(tenant_id: str, contact_ids: Sequence[str]) -> list[ContactRef]`;
  - `find_by_emails(tenant_id: str, emails: Sequence[str]) -> list[ContactRef]`;
  - `find_by_phones(tenant_id: str, phones: Sequence[str]) -> list[ContactRef]`;
  - `find_by_geohash6(tenant_id: str, geohash6: str) -> list[ContactRef]`.
- **R4: domain helpers.**
  - `domain.normalize.normalize_email(s) -> str | None` and
    `domain.normalize.normalize_phone(s) -> str | None`, with E.164 and default country +1.
    They accept the SPEC-01 human formats and are the same functions the seed and the lexical
    baseline use.
  - `domain.geohash.encode(lat, lng, precision) -> str`.
  - `domain.vocab`:
    - `PROPERTY_TYPES`, `INTENTS`, `FEATURES` (canonical);
    - `canonical_feature(term: str) -> str | None`;
    - term tables or matchers usable on free text: `find_features(text)`,
      `find_property_type(text)`, `find_intent(text)`.
- **R5: `ports.Geocoder.geocode(text: str) -> GeoMatch | None`** (async). The gazetteer adapter
  normalises its input the way SPEC-01 aliases are written (lower case, single spaces, no
  punctuation). It matches `"<house number> <street alias>"` as a street with `fine` precision,
  and a bare zip or city with `coarse` precision.
- **R6: model ports and fakes.**
  - `ChatModel.extract_signals(text: str, *, source: str) -> dict[str, Any]`.
  - `Embedder.model_id`, `Embedder.dims` and `async embed_documents(texts) -> list[list[float]]`.
  - `HashingEmbedder(dims)` with `model_id == f"hashing-v1@{dims}"`.
  - `HeuristicChatModel(...)` scriptable per exact input text (dict, non-dict, `Exception`,
    `Delay`), with a `calls` list. Please publish the exact constructor arguments.
  - The OpenAI `extract_signals` must not coerce a malformed tool call to `{}`. It should
    return the parsed object as-is, or raise `ModelError`, so S02-AC-17 holds for the live
    provider too.
- **R7: `pyproject.toml`.**
  - import-linter ARCH-03a ignores `contact_search.ingestion.extract -> pyarrow` and
    `contact_search.ingestion.chunking -> langchain_text_splitters`, as in the skill.
  - mypy `[[tool.mypy.overrides]] module = ["pyarrow", "pyarrow.*"]
    ignore_missing_imports = true`.
  - pytest `pythonpath = ["."]` (or equivalent), so `from tests.fakes.ingest import ...` works
    under `--import-mode=importlib`.
  - Dependencies: pyarrow, rapidfuzz, langchain-text-splitters. All three are already in A.8,
    so no new dependency is needed.
- **R8: `bootstrap/common.py`.**
  - `load_settings() -> Settings`, built inside the function.
  - `build_models(settings) -> Models` (PLAN-00 settled a frozen dataclass with `chat`,
    `embedder`, `geocoder`), lazy for openai. `load_settings`, `build_geocoder` and
    `build_chat_model` raise `ConfigError`, which P02b-T1 maps to exit 2.
  - `build_geocoder(settings) -> Geocoder`, reading `settings.data_dir / "gazetteer.json"`.
  - `mongo_client(settings)`, or the equivalent in `adapters/mongo/client.py`.
  - `Settings` fields used: `model_provider`, `chat_model`, `embed_model`, `embed_dims`,
    `mongodb_uri`, `db`, `today: date | None`, `data_dir: Path`.
- **R9: test infrastructure.**
  - `cli.main(argv: list[str] | None = None) -> int` dispatches `ingest` to
    `contact_search.bootstrap.ingest:main(argv_after_subcommand)`.
  - `tests/conftest.py` exposes an integration fixture that yields a unique throwaway database
    name on the configured URI and drops it at teardown. It must be usable from sync tests and
    at module scope, or document its scope. `atlas_uri` should be session-scoped, so a
    module-scoped fixture can request it. If only function-scoped fixtures exist, P02b-T2
    names and drops its own `hcs_test_<uuid8>` database.

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | **Batch-2 window gap (cross-spec).** `run_upper_bound` is `HCS_TODAY` at 23:59:59Z. Batch-2 `updated_at` values fall in the 7 days before the same `today` (SPEC-01 S01-AC-24). A batch-1 run at `HCS_TODAY=2026-06-01` therefore moves the watermark past every batch-2 row, and run 3 in the SPEC-01 sequence diagram reads nothing. | Integration tests run batch-1 ingests at `HCS_TODAY=2026-05-24`, a date between the batch-1 maximum (at least 30 days before) and the batch-2 minimum, and run 3 at `2026-06-01`. Synth always runs at `2026-06-01`. No spec change. A spec owner may later choose to have synth batch 2 use a later `today`. | High for test design. `make e2e` (batch 1 only) is unaffected. |
| 2 | BLUEPRINT lists P02b's dependencies as P02a and P03 only, but its integration test needs P01's `hcs synth` output (AC-12 equality with the manifest). | Keep the DAG: P01 is wave 1, so it is complete before wave 2. Record the implicit dependency here. | Low. |
| 3 | BLUEPRINT path `tests/fakes/ingest`: package or module? | A single module, `tests/fakes/ingest.py`, imported as `tests.fakes.ingest`, so P00 needs no extra `__init__.py`. P04a should mirror this (`tests/fakes/search.py`). | Low. Naming consistency across plans. |
| 4 | Gazetteer `neighbourhood` entries carry `precision: "fine"`, while Contracts 5 says "fine match (address or street)". | Follow `GeoMatch.precision`. A neighbourhood match sets geohashes, because it is a point with fine precision in the gazetteer. | Low. Affects geo fields of notes that name only a neighbourhood. |
| 5 | Features merge when both structured columns (listing) and rules give features. | The sorted union of structured and rule features. The model fills only when that union is empty. | Low. Listing `features` may gain description-mentioned vocabulary terms. |
| 6 | The model-call timeout at ingestion has no `HCS_*` setting (Contracts 11). | Module constant `EXTRACT_TIMEOUT_S = 30.0`, passed through `IngestConfig`. Tests override it to 0.05 s. No new setting. | Low. |
| 7 | How the Contracts 10 header renders `retry_of` for a normal run. | `retry_of=none`. | Low. Format tests pin it. |
| 8 | Stage at which `tenant_conflict` is detected. | Detected at A4, before rules and the model, so no tokens are spent. Recorded with stage `upsert` and reason `tenant_conflict`, as the spec says. | Low. |
| 9 | A listing `property_type` outside the enum (SPEC-01 never produces one). | Treated as absent and logged as a drop. Not dead-lettered, because S02-AC-9 names only `beds`. | Low. |
| 10 | Reconciliation line for a source that aborts mid-way (any `StoreError`, including `StoreUnavailable`). | Print the counts reached plus an `error: source=<name> reason=<code>` line on stderr, where `<code>` is `store_unavailable` or `store_error` (P02a-T10 step 6). Leave the watermark unchanged and exit 1 (S02-AC-5). The `read = upserted + skipped + dlq` assertion of S02-AC-6 is tested on completed sources. | Low. |
| 11 | **Cross-plan with PLAN-SPEC-03.** S03-AC-12 and S03-AC-25 promise exit 2 from `hcs ingest`. P03 is wave 1 and cannot run `hcs ingest`. | P03 provides `vector_index_dimensions` and `find_foreign_embedding_model` on `MongoIngestStore`, and its adapters raise `StoreUnavailable` on connection failure. The end-to-end exit-2 proof is `test_s02_ac29_*` and `test_s02_ac36_*` in P02b-T3, which PLAN-SPEC-03 cites. PLAN-00 is now settled and approved: the `IngestStore` signature set and the `DocState` / `DocWriteResult` / `ChunkDocument` shapes in R1/R2 are PLAN-00's ("Shared contracts", request-resolution table), including `write_document_chunks -> list[DocWriteResult]` and `get_watermarks() -> dict[str, datetime]`. P02a and P03 build against the same names. A store-side `ok=False` reason (e.g. P03's `invalid_chunk`) is always dead-lettered as `upsert` / `write_error`, because Contracts 9 has no other write code. | Low. Settled by PLAN-00; no open request remains for `ports.py`. |
| 12 | S05-AC-7 forbids reading the manifest in `src/` outside synth and eval. | Only `tests/integration/test_ingestion_idempotency.py` reads `manifest.json`. No `src/` path in this plan mentions `manifest`. | Low. |
| 13 | CR to PLAN-00: R1-R9 above. | PLAN-00 adds them. If PLAN-00 names differ, PLAN-00 wins and P02a adapts the call sites without editing P00 files. | High. P02a cannot start its pipeline task (T9) without R1-R3 and R5-R6. |

## Definition of done
P02a:
- [ ] `uv run ruff check src/contact_search/domain/hashing.py src/contact_search/domain/rules.py src/contact_search/domain/extraction.py src/contact_search/domain/entity_resolution.py src/contact_search/ingestion tests/fakes/ingest.py tests/unit/ingestion`
- [ ] `uv run ruff format --check` on the same paths
- [ ] `uv run lint-imports`
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q -m "not integration and not eval"`
- [ ] `uv run pytest --collect-only -q tests/unit/ingestion -k "test_ac10_ or test_ac11_ or test_ac12_ or s02_ac"` lists at least one test for each of AC-10, AC-11, AC-12 and S02-AC-1..36
- [ ] Grep checks print nothing:
  - `grep -rnE '(^|[^_.a-zA-Z])hash\(' src/contact_search/domain src/contact_search/ingestion`
  - `grep -rnE 'date\.today\(|datetime\.(now|utcnow)\(' src/contact_search/domain src/contact_search/ingestion`
  - `grep -rn 'manifest' src/contact_search/ingestion`
- [ ] No file changed outside the P02a owned paths

P02b:
- [ ] `uv run ruff check src/contact_search/bootstrap/ingest.py tests/integration/test_ingestion_idempotency.py`
- [ ] `uv run ruff format --check` on the same paths
- [ ] `uv run lint-imports`
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q -m "not integration and not eval"`
- [ ] `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ingestion_idempotency.py`
- [ ] BLUEPRINT e2e excerpt, with `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01`:
  - `uv run hcs synth --seed 42 && uv run hcs indexes apply --wait && uv run hcs seed contacts`, then three ingest runs:
  - `uv run hcs ingest --all`: the run-1 reconciliation line holds and records digest D1;
  - `uv run hcs ingest --all`: `upserted=0` on every line;
  - `uv run hcs ingest --all --retry-window run-000001`: the digest equals D1.
- [ ] `uv run pytest --collect-only -q -m integration -k "test_ac10_ or test_ac11_ or test_ac12_ or s02_ac29_ or s02_ac36_"` lists integration tests
- [ ] No file changed outside the P02b owned paths
