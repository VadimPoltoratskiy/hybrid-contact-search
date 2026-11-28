# PLAN-00: Foundation
Spec: BLUEPRINT (`docs/design/BLUEPRINT.md`: layout, rule IDs, D3-D14, phase DAG, Appendix A) + `docs/constitution.md` + `docs/adr/ADR-001..012` + the shared contracts that SPEC-02, SPEC-03 and SPEC-04 consume from P00
Phases: P00
Execution mode: multi
Depends-on phases: none (needs approved specs; all six are `Status: approved`)

## Goal
Lay the shared ground that every later phase builds on and cannot edit. That means:
- pinned dependencies and the tool configuration: ruff, mypy, pytest markers with socket
  blocking, and import-linter contracts for ARCH-01..08;
- the package skeleton;
- the domain types, the seven async ports and `Settings`;
- the pure helpers: geohash, normalisation and vocabulary;
- the offline gazetteer, the deterministic fakes and the OpenAI adapters;
- the Mongo client helpers, the composition-root helpers, the lazy CLI dispatch, the hermetic
  conftest, atlas-local in Docker and the `make e2e` sequence;
- the Atlas capability test (A.6) that gates ADR-008.

## Phase P00: Foundation (wave 0)

Owned paths (exact; this phase is the only one in wave 0):
- Repo root: `pyproject.toml`, `uv.lock`, `.python-version`, `docker-compose.yml`, `Makefile`,
  `README.md`, `.env.example`
- `src/contact_search/__init__.py`, `src/contact_search/cli.py`,
  `src/contact_search/config.py`, `src/contact_search/ports.py`
- `src/contact_search/domain/__init__.py`, `src/contact_search/domain/models.py`,
  `src/contact_search/domain/contracts.py`, `src/contact_search/domain/vocab.py`,
  `src/contact_search/domain/geohash.py`, `src/contact_search/domain/normalize.py`
- `src/contact_search/adapters/__init__.py`, `src/contact_search/adapters/openai_models.py`,
  `src/contact_search/adapters/fake_models.py`, `src/contact_search/adapters/gazetteer.py`
- `src/contact_search/adapters/mongo/__init__.py`, `src/contact_search/adapters/mongo/client.py`
- `src/contact_search/bootstrap/__init__.py`, `src/contact_search/bootstrap/common.py`
- Package skeleton for later phases. These are empty files only. Later phases never create
  them:
  - `src/contact_search/ingestion/__init__.py`
  - `src/contact_search/query/__init__.py`
  - `src/contact_search/api/__init__.py`
  - `src/contact_search/synth/__init__.py`
  - `src/contact_search/eval/__init__.py`
- Tests:
  - `tests/__init__.py`, `tests/conftest.py`
  - `tests/fakes/__init__.py`
  - `tests/unit/__init__.py`, `tests/integration/__init__.py`, `tests/eval/__init__.py`
  - `tests/unit/foundation/**`
  - `tests/integration/test_atlas_capabilities.py`

Not created by P00, on purpose:
- No file at all under `src/contact_search/api/static/`. It is a P06 data directory, not a
  package (PLAN-SPEC-06 R0-2).
- No `__init__.py` in the per-area test directories that other phases own, for example
  `tests/unit/synth/`, `tests/unit/api/` or `tests/fakes/ingest`. Each owner creates its own if it
  needs one. `--import-mode=importlib` together with `pythonpath = ["."]` makes them optional.
- No `indexes/*.json`. Those are P03's.

Concurrent phases in this wave: none. Wave 1 (P01, P02a, P03, P04a) starts only after this
plan's gate is green and the capability test passes (S00-AC-5). If the capability test fails,
stop and revisit ADR-008.

### Shared contracts frozen by P00 (the reference for every later plan)

Later phases treat these names and signatures as fixed. A change after P00 is a change request
to PLAN-00, not a local edit. Pydantic models are `ConfigDict(frozen=True, extra="forbid")`.
Sequence fields are typed `tuple[...]` and accept any sequence on input. Datetimes must be
tz-aware UTC, and a validator rejects naive ones.

**`domain/contracts.py`** holds closed vocabularies and constants: pure data, no logic.
- Literal types:
  - `SourceName`: `showing_notes`, `call_summaries`, `email_log`, `open_house_signins`,
    `listing_descriptions`, `crm_activity`. `SOURCES` is a tuple in that order.
  - `LinkMethod`: `contact_id`, `email`, `phone`, `name_geohash6`.
  - `PropertyType`: `house`, `condo`, `townhouse`, `land`, `multi_family`.
  - `Intent`: `buyer`, `seller`, `renter`, `investor`.
  - `QueryClass`: `name`, `email`, `phone`, `descriptive`.
  - `RelaxationStep`: `drop_timeframe`, `widen_geohash5`, `drop_features`.
  - `DropReason`: `unknown_field`, `wrong_type`, `too_long`, `not_allowed`, `out_of_range`,
    `invalid_date`, `not_geocodable`, `too_many_items`, `malformed`.
  - `DeadLetterStage`: `normalise`, `extract`, `resolve`, `embed`, `upsert`.
  - `DeadLetterReason`: the 15 codes of SPEC-02 Contracts 9.
  - `Precision`: `fine`, `coarse`.
  - `PlaceKind`: `street`, `neighbourhood`, `zip`, `city`.
  - `Role`: `team_lead`, `agent`.
  - `EventType`: `click`, `open`.
- Constants:
  - The DESIGN §3.5 caps: `NAME_FRAGMENT_MAX_LEN = 60`, `LOCATION_TEXT_MAX_LEN = 80`,
    `SEMANTIC_TEXT_MAX_LEN = 300`, `FEATURES_MAX = 5`, `BEDS_MIN = 0`, `BEDS_MAX = 12`,
    `TIMEFRAME_MAX_YEARS = 10`.
  - The SPEC-02 Contracts 4 caps: `PERSON_NAMES_MAX = 5`, `ADDRESSES_MAX = 3`.
  - The splitter and batching values from A.2 and D11: `CHUNK_SIZE = 1600`,
    `CHUNK_OVERLAP = 200`, `EMBED_BATCH_SIZE = 16`.
- The three function schemas, each a JSON-schema dict in OpenAI function format with no
  tenant, agent, scope, contact, link or coordinate property:
  - `PARSE_QUERY_FN`: DESIGN §3.5 and B2 fields `name_fragment`, `location_text`,
    `property{type, beds, features}`, `intent`, `timeframe{from, to}` and `semantic_text`.
    The enums include `unknown`.
  - `EXTRACT_SIGNALS_FN`: exactly DESIGN A6.
  - `EXPLAIN_FN`: `{text: string, citations: string[]}`.

**`domain/models.py`** holds the shared types and exceptions:
- Access:
  - `AuthContext(user_id: str, tenant_id: str, visible_agent_ids: tuple[str, ...], role: Role)`
  - `SecurityScope(tenant_id: str, visible_agent_ids: tuple[str, ...])`. P00 only defines
    the type. It is constructed only in `domain/security.py` (P04a, SEC-P2). An empty agent
    tuple is valid, and the query service fails closed on it (S04-AC-4).
- Geo:
  - `DateRange(start: date, end: date)`, with `start <= end`.
  - `GeoMatch(place_id: str, kind: PlaceKind, name: str, precision: Precision, lat: float,
    lng: float, zip: str | None, city: str | None, neighbourhood: str | None, geohash6: str,
    geohash5: str)`. The geohashes are always computed from `lat` and `lng`. Consumers use
    `precision` to decide whether to use them (ADR-002).
- Ingestion (SPEC-02):
  - `CanonicalDocument(doc_id, tenant_id, source: SourceName, text, attrs: DocAttrs,
    contact_keys: ContactKeys, structured: StructuredFields, event_date: date,
    updated_at: datetime)`, where:
    - `DocAttrs(agent_id: str, listing_id: str | None = None, event_type: str | None = None)`
    - `ContactKeys(contact_id: str | None = None, emails: tuple[str, ...] = (),
      phones: tuple[str, ...] = ())`
    - `StructuredFields(person_names=(), addresses=(), zip=None, city=None,
      property_type=None, beds=None, baths=None, price=None, features=())`
  - `ContactLink(contact_id: str, confidence: float in [0, 1], method: LinkMethod)` (D10)
  - `ChunkDocument`, with every SPEC-02 Contracts 7 field:
    - `chunk_id`, `doc_id`, `ordinal: int >= 0`, `tenant_id`;
    - `agent_ids: tuple[str, ...]`, with `min_length=1` (D8);
    - `links: tuple[ContactLink, ...]`, `contact_ids: tuple[str, ...]`;
    - `source: SourceName`;
    - `event_date: datetime`, at UTC midnight (the stored BSON date);
    - `text`;
    - `zip | None`, `city | None`, `neighbourhood | None`, `geohash5 | None`,
      `geohash6 | None`;
    - `property_type: PropertyType | None`, `beds: int | None`,
      `features: tuple[str, ...]`, `intent: Intent | None`;
    - `embedding: tuple[float, ...]`, `embedding_model: str`.
  - `ContactRef(contact_id: str, first_name: str, last_name: str)`
  - `DocState(doc_id: str, tenant_id: str, content_hash: str, last_run_id: str)`
  - `SourceWindow(from_: datetime | None, to: datetime)`, with alias `from` and
    `populate_by_name`
  - `RunRecord(run_id: str, retry_of: str | None, run_upper_bound: datetime,
    windows: dict[str, SourceWindow])`
  - `DeadLetterRecord(run_id: str, stage: DeadLetterStage, doc_id: str | None,
    reason: DeadLetterReason, at: datetime)`
  - `DocumentChunks(doc_id: str, tenant_id: str, chunks: tuple[ChunkDocument, ...])`
  - `DocWriteResult(doc_id: str, ok: bool, chunks_written: int, chunks_deleted: int,
    reason: str | None)`. `reason` is a short code and never content.
- Query (SPEC-04):
  - `ParsedProperty(type: PropertyType | None = None, beds: int | None = None,
    features: tuple[str, ...] = ())`
  - `ParsedQuery(name_fragment: str | None = None, location_text: str | None = None,
    property: ParsedProperty = ParsedProperty(), intent: Intent | None = None,
    timeframe: DateRange | None = None, semantic_text: str | None = None)`. This is the
    validated form. The raw form is the untrusted `object` returned by `ChatModel`.
  - `GeoCircle(lat: float, lng: float, radius_m: int)`
  - `LocationFilter(field: Literal["geohash6", "geohash5", "zip", "city"],
    values: tuple[str, ...])`, holding 1 to 9 values
  - `LexicalQuery(name_text: str | None = None, email: str | None = None,
    phone: str | None = None, near: GeoCircle | None = None,
    coarse: LocationFilter | None = None, limit: int = 50)`. `coarse.field` must be `zip` or
    `city`. `limit` is 1 to 50. The query covers both the D9 baseline (name, email, phone) and
    the hybrid retriever (name fragment, `near`, `coarse`).
  - `VectorQuery(vector: tuple[float, ...], location: LocationFilter | None = None,
    features: tuple[str, ...] = (), timeframe: DateRange | None = None,
    num_candidates: int = 200, limit: int = 50)`, with `limit <= num_candidates <= 10000`
  - `LexicalHit(contact_id, first_name, last_name, score: float)`
  - `ChunkView(chunk_id, doc_id, source: SourceName, event_date: date, text,
    links: tuple[ContactLink, ...])`
  - `VectorHit(ChunkView)`, which adds `score: float`
  - `EvidencePassage(chunk_id: str, text: str, source: SourceName, event_date: date)`
  - `SearchResult(contact_id, name, score: float, lexical_rank: int | None = None,
    semantic_rank: int | None = None, evidence: tuple[EvidencePassage, ...] = ())`
  - `SearchResponse(search_id: str, query_class: QueryClass, degraded: bool,
    relaxations: tuple[RelaxationStep, ...], results: tuple[SearchResult, ...],
    possible_new_leads: tuple[EvidencePassage, ...])` (A.5)
  - `Explanation(text: str, citations: tuple[str, ...])`
  - `SearchRecordResult(contact_id: str, evidence_chunk_ids: tuple[str, ...])`
  - `SearchEvent(type: EventType, contact_id: str, at: datetime)`
  - `SearchRecord(search_id, user_id, tenant_id, created_at: datetime,
    query_class: QueryClass, degraded: bool, relaxations: tuple[RelaxationStep, ...],
    query_text: str | None, results: tuple[SearchRecordResult, ...],
    possible_new_lead_chunk_ids: tuple[str, ...], events: tuple[SearchEvent, ...] = ())`
- Exceptions. They are domain-neutral, so `ingestion` and `query` never import pymongo or
  openai:
  - `ModelError(Exception)`
  - `StoreError(Exception)`
  - `StoreUnavailable(StoreError)`
  - `GeocoderError(Exception)`

**`ports.py`** has exactly the seven `typing.Protocol` classes. They import only `domain`
(ARCH-02). Every method is `async` except `IngestStore.iter_chunks`, which is an async iterator.

```python
class ChatModel(Protocol):
    model_id: str                                     # "heuristic-v1" (fake) / HCS_CHAT_MODEL (openai); SPEC-05 report
    async def parse_query(self, query: str, *, today: date) -> object: ...          # raw, untrusted (SEC-P3)
    async def extract_signals(self, text: str, *, source: str) -> object: ...       # raw, untrusted
    async def explain(self, query: str, passages: Sequence[EvidencePassage]) -> object: ...  # raw {text, citations}

class Embedder(Protocol):
    model_id: str                                     # "<model>@<dims>", stored as embedding_model
    dims: int
    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...
    async def embed_query(self, text: str) -> list[float]: ...

class Geocoder(Protocol):
    async def geocode(self, text: str) -> GeoMatch | None: ...                      # raises GeocoderError

class IngestStore(Protocol):
    async def vector_index_dimensions(self) -> int | None: ...                     # None = contact_chunks_vec missing
    async def find_foreign_embedding_model(self, expected: str) -> str | None: ... # a chunk lacking the field counts as foreign
    async def latest_run_id(self) -> str | None: ...
    async def record_run(self, run: RunRecord) -> None: ...
    async def get_run(self, run_id: str) -> RunRecord | None: ...
    async def get_watermarks(self) -> dict[str, datetime]: ...                     # absent source = no watermark
    async def set_watermark(self, source: str, value: datetime, run_id: str) -> None: ...
    async def get_doc_states(self, doc_ids: Sequence[str]) -> dict[str, DocState]: ...
    async def commit_doc_states(self, states: Sequence[DocState]) -> None: ...
    async def write_document_chunks(self, docs: Sequence[DocumentChunks]) -> list[DocWriteResult]: ...  # per-doc, never raises for one doc
    async def append_dead_letters(self, records: Sequence[DeadLetterRecord]) -> None: ...
    async def count_dead_letters(self, run_id: str) -> int: ...
    def iter_chunks(self) -> AsyncIterator[ChunkDocument]: ...                     # sorted by chunk_id (digest)

class ContactDirectory(Protocol):                     # read-only; every call is one tenant
    async def find_by_contact_ids(self, tenant_id: str, contact_ids: Sequence[str]) -> list[ContactRef]: ...
    async def find_by_emails(self, tenant_id: str, emails: Sequence[str]) -> list[ContactRef]: ...
    async def find_by_phones(self, tenant_id: str, phones: Sequence[str]) -> list[ContactRef]: ...
    async def find_by_geohash6(self, tenant_id: str, geohash6: str) -> list[ContactRef]: ...

class SearchStore(Protocol):                          # scope first, required, no default (SEC-P2)
    async def lexical_search(self, scope: SecurityScope, query: LexicalQuery) -> list[LexicalHit]: ...
    async def vector_search(self, scope: SecurityScope, query: VectorQuery) -> list[VectorHit]: ...
    async def hydrate_contacts(self, scope: SecurityScope, contact_ids: Sequence[str]) -> list[ContactRef]: ...
    async def fetch_chunks(self, scope: SecurityScope, chunk_ids: Sequence[str]) -> list[ChunkView]: ...

class SearchLog(Protocol):
    async def write_search(self, record: SearchRecord) -> None: ...
    async def get_search(self, search_id: str) -> SearchRecord | None: ...
    async def append_event(self, search_id: str, event: SearchEvent) -> None: ...
```

Error contract: store adapters raise `StoreError` or `StoreUnavailable`, model adapters raise
`ModelError`, and the geocoder raises `GeocoderError`. Timeouts are applied by the caller with
`asyncio.timeout` or `wait_for`, so they surface as `TimeoutError`.

**`domain/normalize.py`** (pure):
- `normalize_email(raw: str) -> str | None`:
  - takes the address out of `"Display Name" <addr>`;
  - trims and lower-cases it;
  - checks it against `^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$`;
  - returns `None` if it does not match.
- `normalize_phone(raw: str) -> str | None`:
  - allowed characters are `0-9 + ( ) - .` and spaces, with `+` only in the leading position;
    anything else returns `None`;
  - 10 digits become `+1` followed by the digits;
  - 11 digits starting with `1` become `+` followed by the digits;
  - a leading `+` with 8 to 15 digits stays `+` followed by the digits;
  - anything else returns `None`.
- `normalize_name(text: str) -> str`: NFKD with combining marks removed, casefold, whitespace
  collapsed and trimmed. This is the normalised full name of SPEC-01, SPEC-02 and SPEC-03.
- `normalize_place(text: str) -> str`: the same accent folding and casefold, every character
  outside `[a-z0-9 ]` turned into a space, then whitespace collapsed. This is the SPEC-01
  alias rule.
- `normalize_query(text: str) -> str`: NFKC, Unicode `Cc` and `Cf` characters removed,
  whitespace runs collapsed to one space, then trimmed. This is the SPEC-04 query
  normalisation. P04a uses it rather than defining its own.

**`domain/geohash.py`** (pure, no library, ADR-002):
- `encode(lat: float, lng: float, precision: int) -> str`, with precision 1 to 12.
- `decode_bbox(cell: str) -> tuple[float, float, float, float]` returns
  `(lat_min, lat_max, lng_min, lng_max)`.
- `neighbours(cell: str) -> list[str]` returns the 8 neighbours in the order
  `n, ne, e, se, s, sw, w, nw`. They wrap across the antimeridian. At the poles, cells beyond
  the pole are omitted.
- `cell_and_neighbours(cell: str) -> tuple[str, ...]` returns the cell followed by its
  neighbours, distinct and in that order: 9 cells for any cell away from the poles.

**`domain/vocab.py`** holds the controlled vocabulary (pure, lower-case). No spec lists the
terms, so P00 fixes them here, and P01 mirrors them under ARCH-07 and checks them in its tests:
- `FEATURES: frozenset[str]`, 16 single-word terms: `pool`, `garage`, `waterfront`, `garden`,
  `fireplace`, `basement`, `balcony`, `patio`, `deck`, `porch`, `solar`, `elevator`, `dock`,
  `workshop`, `sauna`, `attic`.
- `FEATURE_ALIASES: Mapping[str, str]`: plurals plus `swimming pool -> pool` and
  `solar panels -> solar`. There are no semantic synonyms, so nothing is tuned to the golden set
  (P7).
- `PROPERTY_TYPES: frozenset[str]` holds the five types.
- `PROPERTY_TYPE_WORDS: Mapping[str, PropertyType]` holds `house`, `houses`, `condo`, `condos`,
  `condominium`, `apartment`, `townhouse`, `townhouses`, `townhome`, `land`, `multi-family`,
  `multifamily` and `duplex`.
- `INTENTS: frozenset[str]`.
- `INTENT_WORDS: Mapping[str, Intent]`:
  - buyer: `buy`, `buying`, `buyer`, `buyers`, `purchase`, `purchasing`
  - seller: `sell`, `selling`, `seller`, `sellers`
  - renter: `rent`, `renting`, `renter`, `renters`, `lease`, `leasing`
  - investor: `invest`, `investing`, `investor`, `investors`, `investment`
- `RELATIVE_DATE_PHRASES: tuple[str, ...]`: `last spring`, `last summer`, `last autumn`,
  `last fall`, `last winter`, `last year`, `this year`, `last month`, `this month`.
- `resolve_relative_date(phrase: str, today: date) -> DateRange | None`:
  - A season is the most recent complete meteorological season whose end is before `today`.
    Spring is Mar-May, summer Jun-Aug, autumn and fall Sep-Nov, winter Dec-Feb.
  - `last year` is the previous calendar year.
  - `this year` runs from 1 January to `today`.
  - `last month` is the previous calendar month.
  - `this month` runs from the first of the month to `today`.
  - These are exactly the SPEC-01 "Timeframe phrases" windows for the four planted phrases.
- `STOPWORDS: frozenset[str]`: a fixed small English list, used by the fakes.
- `RELATIVE_DATE_WORDS: frozenset[str]`: the words of `RELATIVE_DATE_PHRASES` (`last`,
  `this`, `spring`, `summer`, `autumn`, `fall`, `winter`, `year`, `month`).
- `ALL_TERMS: frozenset[str]`: every surface token of the features, aliases, property-type
  words, intent words and relative-date phrases. It is the vocabulary part of the router
  exclusion list (S04-Q10) and the P01 disjointness set (S01-AC-22).
- Helpers:
  - `canonical_feature(term: str) -> str | None`
  - `find_features(text: str) -> list[str]`, in order of first appearance, de-duplicated
  - `find_property_type(text: str) -> PropertyType | None`, first match
  - `find_intent(text: str) -> Intent | None`, first match
  - `find_relative_date(text: str) -> str | None`, longest phrase first

**`config.py`** contains `Settings(BaseSettings)` with `env_prefix="HCS_"`, `extra="ignore"`
and `env_file=None` by default. Bootstrap passes `_env_file=".env"`, and tests pass
`_env_file=None`. Its fields are the A.3 settings plus the SPEC-04 S04-Q3 default:

| Field | Type, default |
|---|---|
| `model_provider` | `Literal["fake","openai"] = "fake"` |
| `chat_model` | `str = "gpt-4.1-mini"` (Open question 1) |
| `embed_model` | `str = "text-embedding-3-small"` |
| `embed_dims` | `int = 512` (8 to 3072) |
| `mongodb_uri` | `SecretStr = "mongodb://localhost:27017/?directConnection=true"` (never printed, SPEC-03) |
| `db` | `str`, defaults to `hcs_fake` or `hcs_openai` by provider (D14); pattern `^[A-Za-z0-9_-]{1,63}$` |
| `semantic_enabled` | `bool = True` |
| `parse_timeout_ms` | `int >= 0`, defaults to 200 (fake) or 1500 (openai) (D4) |
| `search_timeout_ms` | `int >= 1`, defaults to 1000 (fake) or 3000 (openai) (S04-Q3) |
| `today` | `date \| None = None` (an invalid ISO value raises `ValidationError`) |
| `data_dir` | `Path = Path("./data")` |
| `rrf_k` | `int = 60` (>= 1) |
| `link_confidence_min` | `float = 0.9` (0 to 1) |
| `query_max_len` | `int = 300` (>= 1) |
| `openai_api_key` | `SecretStr \| None = None`, read from `OPENAI_API_KEY` (validation alias, no prefix) |

Explicit env values always win over the provider-dependent defaults. The defaults are resolved
in a `model_validator(mode="before")`, so the model stays frozen.

**`cli.py`** (no logic; ARCH-06):
- `main(argv: Sequence[str] | None = None) -> int`. The `[project.scripts]` entry is
  `hcs = "contact_search.cli:main"`.
- `DISPATCH`:

  | Command | Target |
  |---|---|
  | `synth` | `contact_search.bootstrap.synth` |
  | `indexes`, `seed` | `contact_search.bootstrap.indexes` |
  | `ingest` | `contact_search.bootstrap.ingest` |
  | `serve` | `contact_search.bootstrap.api` |
  | `eval` | `contact_search.bootstrap.eval` |

- The target is called as `main(argv) -> int`.
- argv rule:
  - Every module receives the arguments after `hcs <command>`. For example,
    `hcs synth --seed 42` calls `bootstrap.synth.main(["--seed", "42"])`.
  - The one exception is `bootstrap.indexes`, which serves two commands. It receives the command
    first: `["indexes", "apply", "--wait"]`, `["indexes", "wait"]`, `["seed", "contacts"]`.
    PLAN-SPEC-03 R9 accepts a leading command word.
- If the target module is missing, `ModuleNotFoundError` for exactly that module name prints
  `hcs <command>: not implemented yet (contact_search.bootstrap.<x>)` to stderr and returns 1.
  Import errors inside an existing module propagate.
- An unknown command, or no command, prints usage listing the six commands and returns 2.
  `-h` and `--help` print the same usage and return 0 only as the first argument. After a
  command they are passed through to the target unparsed, like every other argument
  (`hcs eval --help` calls `bootstrap.eval.main(["--help"])`, PLAN-SPEC-05 R4).

**`adapters/gazetteer.py`** reads the SPEC-01 `gazetteer.json` shape: `version` plus
`entries[]` with `place_id`, `kind`, `name`, `aliases`, `lat`, `lng`, `zip`, `city`,
`neighbourhood` and `precision`. Its API:
- `class Gazetteer`, implementing `Geocoder`:
  - `from_file(path: Path) -> Gazetteer` raises `GazetteerFileError(path, reason)`;
  - `from_entries(entries: Sequence[Mapping[str, object]]) -> Gazetteer`;
  - `lookup(text: str) -> GeoMatch | None` is sync and pure;
  - `async geocode(text: str) -> GeoMatch | None` wraps `lookup`;
  - `scan(text: str) -> list[tuple[int, int, GeoMatch]]` returns longest non-overlapping
    token-span matches, left to right;
  - `place_tokens() -> frozenset[str]` returns every token of every normalised name and alias
    (the router exclusion list, S04-Q10);
  - `place_names() -> list[str]` returns every normalised name and alias, sorted, so the router
    can exclude multi-word places (PLAN-SPEC-04 R00-9, OQ-1);
  - `entries` returns a tuple of `GeoMatch`.
- Lookup normalises the input with `normalize_place` and caps it at 200 characters. It tries an
  exact name or alias first. If that fails, it strips a leading house number
  (`^\d+[a-z]?\s+`) and retries.
- A duplicate normalised name or alias across entries raises `GazetteerFileError`. SPEC-01
  guarantees uniqueness (S01-AC-7).

**`adapters/fake_models.py`** is the default provider (A.1):
- `Delay(seconds: float, then: Scripted | None = None)` is a frozen dataclass.
- `Scripted = Mapping[str, object] | Sequence[object] | str | int | float | None |
  BaseException | Delay`. A dict or any non-dict value is returned as-is. An exception
  instance is raised. A `Delay` sleeps with `asyncio.sleep`, then applies `then`, or falls
  through to the heuristic when `then` is `None`.
- `HashingEmbedder(dims: int = 512, *, script: Mapping[str, Scripted] | None = None)`:
  - `model_id = f"hashing-v1@{dims}"`;
  - the feature function and the blake2b hashing are exactly as in the
    `langchain-openai-adapters` skill, section 7;
  - stopwords come from `vocab.STOPWORDS`;
  - the output is L2-normalised and never the zero vector;
  - `calls: list[tuple[str, str]]` records one entry per text;
  - a scripted value for a text can be a vector, an exception or a `Delay`.
- `HeuristicChatModel(gazetteer: Gazetteer, *, parse_script=None, extract_script=None,
  explain_script=None, label: str = "heuristic-v1")`:
  - each script is `Mapping[str, Scripted]`, keyed by the exact input text: `query` for
    `parse_query` and `explain`, `text` for `extract_signals`;
  - `model_id = label`;
  - `calls: list[tuple[str, str]]` records `(method, input)`.
  - The heuristic outputs are defined in P00-T7.

**`adapters/openai_models.py`** contains `OpenAIChatModel`, `OpenAIEmbedder` and the pure prompt
builders. LangChain and openai are imported lazily, inside constructors and methods only.

**`adapters/mongo/client.py`** (per PLAN-SPEC-03 R4). P03 owns index apply, the queryable wait
and the dimensions read in `mongo/indexes.py`, and this module defines no competing helpers:
- `DEFAULT_URI = "mongodb://localhost:27017/?directConnection=true"`
- `create_client(uri: str, *, server_selection_timeout_ms: int | None = None,
  event_listeners: Sequence[CommandListener] = ()) -> AsyncMongoClient[dict[str, Any]]`, with
  `tz_aware=True` and `appname="hcs"`
- `async ping(client) -> None` raises `AtlasUnavailable`. The message says to run
  `docker compose up -d --wait` and never contains the URI.
- `async ensure_collection(db, name) -> None` is idempotent.
- `probe_vector(dims: int) -> list[float]` returns `[1.0, 0.0, ...]`.
- `async count_searchable(coll, *, kind: Literal["search", "vectorSearch"], index: str,
  tenant_id: str, dims: int | None = None, cap: int = 10000) -> int`
- `async wait_until_searchable(coll, *, kind, index, tenant_id, expected: int,
  dims: int | None = None, timeout_s: float = 30, poll_s: float = 0.25) -> None` raises
  `SearchNotVisible(index, tenant_id, expected, observed)`, a `TimeoutError` subclass.
- Exceptions: `AtlasUnavailable(Exception)`, `SearchNotVisible(TimeoutError)`.

**`bootstrap/common.py`** (the composition-root helpers; only bootstrap imports config and
adapters, ARCH-06):
- `load_settings(*, env_file: str | None = ".env") -> Settings` constructs the settings inside
  the function. `ConfigError` wraps a `ValidationError`, naming the setting but not the value.
- `resolve_today(settings) -> date` returns `settings.today`, or else
  `datetime.now(UTC).date()`.
- `build_geocoder(settings) -> Gazetteer` reads `settings.data_dir / "gazetteer.json"`, and
  `ConfigError` names the file.
- `build_embedder(settings) -> Embedder`.
- `build_chat_model(settings, *, gazetteer: Gazetteer) -> ChatModel`. For openai, a missing
  `OPENAI_API_KEY` raises `ConfigError("OPENAI_API_KEY is required when HCS_MODEL_PROVIDER=openai")`.
- `@dataclass(frozen=True) class Models(chat: ChatModel, embedder: Embedder,
  geocoder: Geocoder)` and `build_models(settings) -> Models`. These import `openai_models`
  only inside the `openai` branch.
- `mongo_client(settings) -> AsyncMongoClient[dict[str, Any]]` is a plain factory, with
  `tz_aware=True`. The caller closes the client, for example in the FastAPI lifespan.
- `mongo_database(settings) -> AbstractAsyncContextManager[AsyncDatabase[dict[str, Any]]]`
  opens and closes the client in the same loop.
- `load_token_registry(path: Path) -> dict[str, AuthContext]` is the only parser of the token
  registry, so there is one token-to-auth-context path (S05-AC-11, S04-AC-43, A.4). P04b's
  `bootstrap.api.load_registry` is a thin wrapper that delegates to it and re-raises as
  `RegistryLoadError(TokenRegistryError)`. P05 calls `bootstrap.api.load_registry`. No other
  module parses the registry (see the reconciliation table, SPEC-05 R3).
  - Its input is a JSON object mapping a non-empty token string to exactly
    `{user_id, tenant_id, visible_agent_ids[], role}`.
  - A missing file, malformed JSON, or an entry with extra, missing or ill-typed fields raises
    `TokenRegistryError`.
  - The error message names the file path and the failing entry's index. It never names the
    token.
- `configure_logging(level: str = "INFO") -> None` installs a stderr handler that renders
  `record.__dict__["event"]` plus the extra fields as one JSON line.
- `class ConfigError(Exception)` and `class TokenRegistryError(ConfigError)`.
- Logging convention for all phases:
  `logger.info("<event>", extra={"event": "<event>", **fields})`. It never carries prompt
  text, warehouse text, tokens or key values. Tests read the extra fields from
  `caplog.records`.

**`tests/conftest.py`** provides these fixtures. Its module level imports only stdlib, `pytest`,
`pytest_asyncio`, `pytest_socket` and `pymongo`. Every `contact_search` import (`Settings`,
`Gazetteer`, the fakes, `create_client`, `DEFAULT_URI`) is done lazily inside the fixture body
that needs it, so the conftest loads before P00-T5..T9 exist and P00-T12 depends on P00-T1 only:
- `pytest_plugins = ("pytester",)`.
- `pytest_collection_modifyitems`: `integration`- and `eval`-marked items get only the
  `allow_hosts(["127.0.0.1", "::1"])` marker, which is enough under the global
  `--disable-socket`. They never get `enable_socket`: pytest-socket checks `enable_socket`
  first in `pytest_runtest_setup` and returns before `allow_hosts` is read, so adding it would
  give those items unrestricted network.
- An autouse `_hermetic_env` fixture, applied to every test:
  - sets `HCS_MODEL_PROVIDER=fake` and `HCS_TODAY=2026-06-01`;
  - deletes `OPENAI_API_KEY`, `LANGSMITH_TRACING`, `LANGCHAIN_TRACING_V2`,
    `LANGSMITH_API_KEY` and `LANGCHAIN_API_KEY`.
  - For unmarked and `integration` tests, it also deletes every other inherited `HCS_*`
    variable except `HCS_MONGODB_URI`, then sets `HCS_DB=hcs_test_default`, so no test writes
    `hcs_fake` or `hcs_openai`.
  - `eval` tests keep the inherited `HCS_DB` and `HCS_DATA_DIR`.
  - It never sets `HCS_DATA_DIR` (PLAN-SPEC-01 R11).
- `make_settings` (function scope) is a factory `(**overrides) -> Settings`, built with
  `_env_file=None`.
- `mini_gazetteer_entries` (plain data: a module-level `list[dict]` in the SPEC-01 entry shape,
  returned by the fixture) and `mini_gazetteer` (function scope,
  `Gazetteer.from_entries(mini_gazetteer_entries)`) are a fixed 9-entry gazetteer:
  - city Harrow Bay;
  - neighbourhoods Lakeview and Old Mill;
  - zips 40712 and 40713;
  - streets Lakeview Drive (`lakeview dr`), Birchwood Lane (`birchwood ln`), Mill Road
    (`mill rd`) and Quarry Street (`quarry st`);
  - coordinates near (30.31, -97.81).
- `fake_embedder` is `HashingEmbedder(512)`, and `fake_chat` is
  `HeuristicChatModel(mini_gazetteer)`.
- `atlas_uri` (session, sync) reads `HCS_MONGODB_URI` from the original environment, or falls
  back to `DEFAULT_URI`. It pings with a sync `pymongo.MongoClient` and a 3 s
  server-selection timeout. If that fails, it calls
  `pytest.fail("Atlas not reachable: run `docker compose up -d --wait`")`. It never skips.
- `atlas_db_name` (function, sync) is a factory `() -> str` that returns unique
  `hcs_test_<uuid8>` names. It drops each name at teardown with a sync client.
- `atlas_module_db_name` (module scope, sync) returns one name per module and drops it at module
  teardown.
- `e2e_db_name` (session, sync) returns the original environment's `HCS_DB`, or `"hcs_fake"`.
  It is for integration tests that read the data `make e2e` produced (P04b).
- `atlas_client` (session scope, `@pytest_asyncio.fixture(scope="session", loop_scope="session")`)
  is an `AsyncMongoClient` from `create_client(atlas_uri)`, closed at session end. Tests that
  use it must be marked `pytest.mark.asyncio(loop_scope="session")` (PLAN-SPEC-04 R00-13). It
  depends on `atlas_uri`, so an unreachable Atlas fails the test and never skips it.
- Async clients are created by each test or fixture in its own loop with `create_client`.
  Module-scoped async fixtures need `@pytest_asyncio.fixture(scope="module",
  loop_scope="module")`, and their tests need `pytestmark = pytest.mark.asyncio(loop_scope="module")`.

### P00-T1: Project scaffold, pinned dependencies and tool configuration
- Action: create the project files and configure the tools. This satisfies ARCH-01..08 (as
  contracts), TEST-01 (socket policy) and A.8.
  - `.python-version` contains `3.13`.
  - `pyproject.toml`, `[project]`:
    - `name = "contact-search"`, `version = "0.1.0"`, `requires-python = ">=3.13,<3.14"`,
      `readme = "README.md"`.
    - Runtime dependencies, pinned exactly to versions at least 2 weeks old on 2026-11-28
      (supply chain, security skill A03):

      | Package | Pin |
      |---|---|
      | fastapi | `0.162.7` |
      | uvicorn | `0.54.0` |
      | pydantic | `2.14.3` |
      | pydantic-settings | `2.16.2` |
      | pymongo | `4.20.0` |
      | pyarrow | `26.0.1` |
      | rapidfuzz | `3.14.6` |
      | langchain-core | `1.8.0` |
      | langchain-openai | `1.8.0` |
      | langchain-text-splitters | `1.1.3` |

    - `[project.scripts] hcs = "contact_search.cli:main"`.
  - `[dependency-groups] dev`:

    | Package | Pin |
    |---|---|
    | pytest | `9.2.0` |
    | pytest-asyncio | `1.5.0` |
    | pytest-socket | `0.8.1` |
    | httpx | `0.28.1` |
    | ruff | `0.17.5` |
    | mypy | `2.4.1` |
    | import-linter | `2.16` |

  - Build system: `requires = ["uv_build>=0.12,<0.13"]`, `build-backend = "uv_build"`,
    `[tool.uv.build-backend] module-name = "contact_search"`. uv_build ships the non-Python files
    in the module directory, so `api/static/**` lands in the wheel (Open question 8).
  - `[tool.ruff]`: `target-version = "py313"`, `line-length = 100`, `src = ["src", "tests"]`.
  - `[tool.ruff.lint]`:
    - `select = ["E","W","F","I","B","UP","SIM","RUF","S","ASYNC","DTZ","PT"]`
    - `[tool.ruff.lint.isort] known-first-party = ["contact_search", "tests"]`
    - per-file-ignores: `tests/**` ignores `S101`, `S105`, `S106`, `S311`, `S603`, `S607`
      (`S311` because tests use `random.Random(seed)` for seeded points, P00-T3);
      `src/contact_search/synth/**` ignores `S311`; `src/contact_search/adapters/openai_models.py`
      ignores `S311` (backoff jitter only).
  - `[tool.ruff.format]`: `quote-style = "double"`.
  - `[tool.mypy]`:
    - `python_version = "3.13"`, `strict = true`, `warn_unreachable = true`,
      `files = ["src"]`, `plugins = ["pydantic.mypy"]`;
    - an override with `ignore_missing_imports = true` for `module = ["pyarrow", "pyarrow.*"]`;
    - `[tool.pydantic-mypy]`: `init_forbid_extra`, `init_typed`,
      `warn_required_dynamic_aliases`.
  - `[tool.pytest.ini_options]`:
    - `minversion = "9.0"`, `testpaths = ["tests"]`, `pythonpath = ["."]`;
    - `addopts = "-ra --strict-markers --strict-config --import-mode=importlib --disable-socket --allow-unix-socket"`;
    - `asyncio_mode = "auto"`, `asyncio_default_fixture_loop_scope = "function"`;
    - `markers = ["integration: needs Docker atlas-local (docker compose up -d --wait)", "eval: golden-set evaluation; slow"]`.
  - `[tool.importlinter]`: `root_package = "contact_search"`,
    `include_external_packages = true`.
    - The contracts are the eleven in python-architecture skill section 6.1, copied verbatim:
      ARCH-01, ARCH-02, ARCH-03a and ARCH-03b, ARCH-04, ARCH-05, ARCH-06, ARCH-07a and
      ARCH-07b, ARCH-08.
    - ARCH-03a is the one with exceptions. It carries `ignore_imports` for
      `contact_search.ingestion.chunking -> langchain_text_splitters` and
      `contact_search.ingestion.extract -> pyarrow`, plus
      `unmatched_ignore_imports_alerting = "warn"`.
    - Add one P00-specific line to the ARCH-01 and ARCH-02 forbidden lists: `tiktoken`.
  - Package skeleton: create every `__init__.py` listed under Owned paths, all empty (no
    re-exports). Do not create `src/contact_search/api/static/`.
  - `README.md`: a short quickstart. Copy the CLAUDE.md "Commands" block and point to the
    BLUEPRINT. No secrets.
  - Run `uv lock` and `uv sync --locked`, and commit `uv.lock`. This is the only phase that runs
    them.
- Owned paths: `pyproject.toml`, `uv.lock`, `.python-version`, `README.md`, all the
  `__init__.py` files listed under Owned paths, and `tests/unit/foundation/test_project.py`
  (P00-T13 extends this file later).
- Depends-on: none
- Skills: python-architecture, security
- Acceptance: S00-AC-1 (configuration part):
  - `uv sync --locked` exits 0.
  - `uv run lint-imports` is not run at T1: `contact_search.ports` (T4) and
    `contact_search.cli` (T11) are source modules of ARCH-02, ARCH-06 and ARCH-07b and do not
    exist yet, so import-linter would fail with "Module ... does not exist". It is first run in
    P00-T15 and the DoD. Never trim a contract to make it pass earlier.
  - `test_s00_ac1_pyproject_pins_only_allowed_dependencies` parses `pyproject.toml` with
    `tomllib`. It asserts that:
    - every runtime and dev dependency is an exact `==` pin;
    - the runtime set is exactly the ten A.8 packages;
    - none of `faker`, `tiktoken`, `langchain-mongodb` or any `geohash` package is declared.
  - `test_s00_ac1_pytest_and_marker_config` asserts:
    - `--disable-socket`, `--allow-unix-socket`, `--import-mode=importlib` and
      `--strict-markers` are in `addopts`;
    - the markers are exactly `integration` and `eval`;
    - `asyncio_mode == "auto"`.
  - `test_s00_ac1_importlinter_contract_names` asserts that the eleven contract names
    `ARCH-01` to `ARCH-08` exist and that the only `ignore_imports` are the two ARCH-03a lines.
  - `test_s00_ac1_package_skeleton_is_empty` asserts that every listed `__init__.py` exists and
    is 0 bytes, and that `src/contact_search/api/static` contains no `__init__.py`.
- Test command: `uv sync --locked && uv run pytest -q tests/unit/foundation/test_project.py -k "s00_ac1_"`
- Known gotchas:
  - `--allow-unix-socket` is required. Without it, the asyncio event loop's `socketpair`
    breaks every async test.
  - External names in import-linter contracts must be top-level packages (`pyarrow`, not
    `pyarrow.parquet`).
  - `langchain-openai 1.8.0` declares `tiktoken` as a hard dependency, so it is installed
    transitively. It must never be imported (D11; S00-AC-10, Open question 2).
  - `langchain-core` pulls in `langsmith`. Tracing env vars are cleared in conftest.
  - Never add `# noqa` or `# type: ignore`, and never add more `ignore_imports`, just to get
    green.
  - Pins are exact (`==`). `uv.lock` pins the transitive dependencies.

### P00-T2: Domain models and closed contracts
- Action: write `domain/contracts.py` and `domain/models.py` exactly as in "Shared contracts".
  They use only stdlib and pydantic (ARCH-01). Validators:
  - Datetimes are tz-aware. `ChunkDocument.event_date` is at UTC midnight.
  - `ChunkDocument.agent_ids` is non-empty (D8).
  - `ContactLink.confidence` is in [0, 1].
  - `DateRange.start <= end`.
  - `LocationFilter` holds 1 to 9 values. `LexicalQuery.coarse.field` is `zip` or `city`.
  - `VectorQuery` requires `limit <= num_candidates <= 10000`.
  - `SourceWindow` serialises `from_` as `from`.
  - No model has a tenant or agent field except `AuthContext`, `SecurityScope`,
    `CanonicalDocument`, `ChunkDocument`, `DocState`, `DocumentChunks` and `SearchRecord`.
    The function schemas in `contracts.py` carry none (SEC-P3, S04-AC-44).
- Owned paths: `src/contact_search/domain/contracts.py`, `src/contact_search/domain/models.py`,
  `tests/unit/foundation/test_models.py`, `tests/unit/foundation/test_contracts.py`
- Depends-on: P00-T1
- Skills: python-architecture, security
- Acceptance: S00-AC-14:
  - Every model rejects extra fields and mutation.
  - `ChunkDocument(agent_ids=[])` and a naive `event_date` raise `ValidationError`.
  - `SourceWindow.model_dump(by_alias=True)` has the key `from`.
  - `ContactLink(method="fuzzy")` raises.
  - `VectorQuery(num_candidates=10, limit=50)` raises.
  - A walk of `PARSE_QUERY_FN`, `EXTRACT_SIGNALS_FN` and `EXPLAIN_FN` finds no property named
    `tenant_id`, `agent_ids`, `scope`, `contact_ids`, `links`, `lat`, `lng` or
    `coordinates`.
  - `PARSE_QUERY_FN["parameters"]["properties"]` has exactly six top-level keys:
    `name_fragment`, `location_text`, `property`, `intent`, `timeframe` and `semantic_text`.
    `property` nests `type`, `beds` and `features`, and `timeframe` nests `from` and `to`,
    which covers all eight DESIGN §3.5 fields.
  - `DeadLetterReason` has exactly 15 values.
  - `SecurityScope` is hashable and frozen.
- Test command: `uv run pytest -q tests/unit/foundation/test_models.py tests/unit/foundation/test_contracts.py -k "s00_ac14_"`
- Known gotchas:
  - Pydantic lax mode coerces `"3"` to `3`. Shared models are internal, so lax mode is fine
    there. Strictness for untrusted input belongs to the P02a and P04a validators and the P04a
    API schemas.
  - `event_date` on `ChunkDocument` is a `datetime`, never a string: date filters on strings
    silently match nothing.
  - Keep `SecurityScope(` construction out of `src/` entirely. The SEC-P2 grep allows only
    `domain/security.py` (P04a).

### P00-T3: Geohash, normalisation and vocabulary
- Action: write `domain/geohash.py`, `domain/normalize.py` and `domain/vocab.py`. All three are
  pure and use the stdlib only (ARCH-01, ADR-002). No geohash library and no Python `hash()`.
  `resolve_relative_date` takes `today` as an argument and never reads the clock (A.10).
- Owned paths: `src/contact_search/domain/geohash.py`, `src/contact_search/domain/normalize.py`,
  `src/contact_search/domain/vocab.py`, `tests/unit/foundation/test_geohash.py`,
  `tests/unit/foundation/test_normalize.py`, `tests/unit/foundation/test_vocab.py`
- Depends-on: P00-T2
- Skills: python-architecture
- Acceptance:
  - S00-AC-2:
    - `encode(57.64911, 10.40744, 11) == "u4pruydqqvj"`.
    - `neighbours("u4pruy") == ["u4pruz","u4prvp","u4prvn","u4prvj","u4pruv","u4prut","u4pruw","u4prux"]`.
    - `neighbours("u4pru") == ["u4r2h","u4r2j","u4prv","u4prt","u4prs","u4pre","u4prg","u4r25"]`.
      This vector crosses a parent cell.
    - `neighbours("dqcjq") == ["dqcjw","dqcjx","dqcjr","dqcjp","dqcjn","dqcjj","dqcjm","dqcjt"]`.
    - `neighbours("9v6kpm") == ["9v6kpq","9v6kpw","9v6kpt","9v6kps","9v6kpk","9v6kph","9v6kpj","9v6kpn"]`.
    - `cell_and_neighbours("9v6kpm")` has 9 distinct cells, the first being `9v6kpm`.
    - `encode(lat, lng, 5) == encode(lat, lng, 6)[:5]` for 200 seeded random points.
    - The centre of `decode_bbox(encode(p, 6))` re-encodes to the same cell.
    - A cell on the antimeridian, for example `encode(0.0, 179.99, 6)`, has 8 distinct
      neighbours, some with negative longitude.
  - S00-AC-11:
    - `normalize_phone` maps each of `+1 512-555-0142`, `(512) 555-0142`, `512.555.0142`,
      `5125550142` and `+15125550142` to `+15125550142`.
    - `normalize_phone("555-0142")`, `normalize_phone("call 5125550142")` and
      `normalize_phone("")` each return `None`.
    - `normalize_email('"Dana Whitlock" <Dana.Whitlock@Example.com>')` returns
      `"dana.whitlock@example.com"`, and `normalize_email("not-an-email")` returns `None`.
    - `normalize_name("  José   O'Brien ") == "jose o'brien"`.
    - `normalize_place("Lakeview Dr.") == "lakeview dr"`.
    - `normalize_query("\u0007 Pool​  near\tLakeview ") == "Pool near Lakeview"`.
  - S00-AC-14 (vocabulary part):
    - `FEATURES` has exactly the 16 listed terms.
    - `canonical_feature("Swimming Pool") == "pool"`.
    - With `today = 2026-06-01`, `resolve_relative_date` gives:

      | Phrase | Window |
      |---|---|
      | `last spring` | 2026-03-01..2026-05-31 |
      | `last summer` | 2025-06-01..2025-08-31 |
      | `last year` | 2025-01-01..2025-12-31 |
      | `last month` | 2026-05-01..2026-05-31 |

    - With `today = 2026-05-31`, `last spring` gives 2025-03-01..2025-05-31.
    - `last winter` on 2026-01-15 gives 2024-12-01..2025-02-28.
    - `find_features("a POOL and two garages, pool") == ["pool", "garage"]`.
    - `ALL_TERMS` contains `selling`, `spring` and `condo`, and does not contain `the`.
- Test command: `uv run pytest -q tests/unit/foundation/test_geohash.py tests/unit/foundation/test_normalize.py tests/unit/foundation/test_vocab.py -k "s00_ac2_ or s00_ac11_ or s00_ac14_"`
- Known gotchas:
  - Bits alternate starting with longitude. `neighbours` must handle parent-cell carry, so use
    the adjacency tables or the bbox-offset method. Both agree on the vectors above.
  - Use `random.Random(seed)` in tests, never the module-level random. Ruff `S311` is ignored
    for `tests/**` (P00-T1), so no `# noqa` is needed.
  - Meteorological winter spans the year boundary.
  - `today - 10 years` on 29 February is a P04a concern (S04-AC-16), not vocab's.
  - The vocabulary carries no synonym tuned to the golden set (P7).

### P00-T4: Ports
- Action: write `ports.py` with exactly the seven Protocols in "Shared contracts". It imports
  `domain` only (ARCH-02). There is no ABC, no `runtime_checkable` registry and no other
  interface (python-architecture section 9).
- Owned paths: `src/contact_search/ports.py`, `tests/unit/foundation/test_ports.py`
- Depends-on: P00-T2
- Skills: python-architecture, security
- Acceptance: S00-AC-8:
  - `test_s00_ac8_exactly_seven_ports` checks that the module's Protocol classes are exactly
    `ChatModel`, `Embedder`, `Geocoder`, `IngestStore`, `ContactDirectory`, `SearchStore` and
    `SearchLog`.
  - `test_s00_ac8_methods_are_async` checks that every public method is a coroutine function,
    except `IngestStore.iter_chunks`, whose return annotation is `AsyncIterator[ChunkDocument]`.
  - `test_s00_ac8_search_store_requires_scope`, the same check as python-architecture 6.3, applied
    to every public `SearchStore` method:
    - it has a parameter `scope`;
    - `scope` has no default;
    - `typing.get_type_hints(fn)["scope"] is SecurityScope`;
    - `scope` is the first parameter after `self`.
  - `test_s00_ac8_ports_speak_domain_types` checks that no annotation in `ports.py` resolves to
    a type from `pymongo`, `bson`, `langchain*`, `openai`, `fastapi` or `starlette`.
  - The SEC-P2 grep
    `grep -rnE 'scope: *(SecurityScope *\| *None|Optional\[SecurityScope\])|scope: *SecurityScope *= *' src/contact_search`
    prints nothing.
- Test command: `uv run pytest -q tests/unit/foundation/test_ports.py -k "s00_ac8_"`
- Known gotchas:
  - `ChatModel` methods return `object`, not `dict`. Scripted malformed outputs (str, list) must
    type-check, and the P02a and P04a validators accept `object` (SEC-P3, D7).
  - An async generator implementation, `async def iter_chunks(self) -> AsyncIterator[...]: ... yield`,
    satisfies the `def iter_chunks(self) -> AsyncIterator[...]` Protocol member under mypy.

### P00-T5: Settings
- Action: write `config.py` with `Settings` exactly as in "Shared contracts". Nothing at module
  level instantiates it (python-architecture section 5). Only `bootstrap` imports it (ARCH-06).
- Owned paths: `src/contact_search/config.py`, `tests/unit/foundation/test_config.py`
- Depends-on: P00-T1
- Skills: python-architecture, security
- Acceptance: S00-AC-6:
  - `Settings(_env_file=None)` gives these defaults:
    - `model_provider == "fake"`, `db == "hcs_fake"`, `parse_timeout_ms == 200`,
      `search_timeout_ms == 1000`, `embed_dims == 512`, `rrf_k == 60`,
      `link_confidence_min == 0.9`, `query_max_len == 300`, `semantic_enabled is True`,
      `today is None`, `data_dir == Path("./data")`;
    - `mongodb_uri.get_secret_value() == "mongodb://localhost:27017/?directConnection=true"`.
  - With `HCS_MODEL_PROVIDER=openai`: `db == "hcs_openai"`, `parse_timeout_ms == 1500`,
    `search_timeout_ms == 3000`.
  - `HCS_PARSE_TIMEOUT_MS=0` gives 0 (S04-AC-35), and an explicit `HCS_DB=x` wins.
  - `HCS_TODAY=2026-13-45` raises `ValidationError`, and `HCS_DB="a b"` raises.
  - `OPENAI_API_KEY=sk-test...` is read into `openai_api_key`. Neither `repr(settings)` nor
    `str(settings)` contains the key or the URI.
  - A test enumerating `Settings.model_fields` finds exactly the A.3 set plus
    `openai_api_key`.
  - `test_s00_ac6_config_import_is_light`: in a subprocess, `import contact_search.config`
    leaves `pymongo`, `bson`, `openai` and every `langchain*` module out of `sys.modules`
    (PLAN-SPEC-01 R3, S01-AC-31).
  - `test_s00_ac6_env_file_relative_to_cwd`: with `monkeypatch.chdir(tmp_path)` and a
    `tmp_path/.env` holding `HCS_DATA_DIR=./x`, `Settings(_env_file=".env").data_dir == Path("./x")`;
    a `.env` only in a parent directory is not read (PLAN-SPEC-01 R2).
- Test command: `uv run pytest -q tests/unit/foundation/test_config.py -k "s00_ac6_"`
- Known gotchas:
  - Tests always pass `_env_file=None`, so a developer's `.env` never leaks into tests.
  - A `validation_alias` on `openai_api_key` bypasses `env_prefix`. Verify that it reads
    `OPENAI_API_KEY` and not `HCS_OPENAI_API_KEY`.
  - Never log the URI. It may carry credentials under the ADR-008 cloud fallback.

### P00-T6: Offline gazetteer adapter
- Action: write `adapters/gazetteer.py` as in "Shared contracts". It implements `Geocoder`
  (ADR-009) and imports `domain` (`geohash`, `normalize`, `models`) only (ARCH-04). It is
  read-only and offline, and every input is capped before normalisation.
- Owned paths: `src/contact_search/adapters/gazetteer.py`, `tests/unit/foundation/test_gazetteer.py`
- Depends-on: P00-T3, P00-T12 (the `mini_gazetteer` fixture)
- Skills: python-architecture, security
- Acceptance: S00-AC-12, using the `mini_gazetteer` fixture:
  - `lookup("14 Lakeview Dr.")` returns the Lakeview Drive street entry, with
    `precision == "fine"`, `geohash6 == encode(lat, lng, 6)` and `geohash5 == geohash6[:5]`.
  - `lookup("LAKEVIEW")` returns the neighbourhood, `lookup("40712")` returns the zip with
    `precision == "coarse"`, and `lookup("Atlantis")` returns `None`.
  - `await geocode(x) == lookup(x)`.
  - `scan("pool near Lakeview Drive in Harrow Bay")` returns exactly two matches: Lakeview Drive
    (the longest, not the neighbourhood) and Harrow Bay.
  - `place_tokens()` contains `lakeview`, `drive`, `dr`, `harrow` and `40712`.
  - `place_names()` contains `harrow bay` and `lakeview dr`, and is sorted.
  - `from_file` reads a `tmp_path` file in the SPEC-01 shape. A duplicate alias, a missing file
    or malformed JSON raises `GazetteerFileError` naming the path.
  - A 10 kB input returns `None` without error.
- Test command: `uv run pytest -q tests/unit/foundation/test_gazetteer.py -k "s00_ac12_"`
- Known gotchas:
  - The gazetteer is the only source of coordinates (P3). Never accept coordinates from input
    text.
  - GeoJSON order (`[lng, lat]`) is the store's concern. Here the fields are named `lat` and
    `lng`.

### P00-T7: Deterministic fakes (default provider)
- Action: write `adapters/fake_models.py` as in "Shared contracts" (A.1, ADR-007).
  - `HashingEmbedder` uses the skill section 7 algorithm verbatim: blake2b with
    `digest_size=8`, index from bytes `[:4]` little-endian, sign from bit `h[4] & 1`, word
    unigrams plus char 3-grams of `#tok#`, and `["__empty__"]` when there are no features.
  - `HeuristicChatModel`, with outputs that are always plain dicts holding every schema key,
    `None` where absent:
    - `parse_query(query, today)`:
      - `location_text` is the canonical `name` of the first longest `gazetteer.scan` match.
      - `property.features` is `vocab.find_features`.
      - `property.type` is `find_property_type`.
      - `property.beds` comes from `(\d{1,2}|one|two|...|twelve)\s*-?\s*(bed|beds|bedroom|bedrooms|br|bd)\b`.
      - `intent` is `find_intent`.
      - `timeframe` is `resolve_relative_date(find_relative_date(query), today)` as
        `{"from": iso, "to": iso}`.
      - `name_fragment` is the first run of 1 to 3 capitalised tokens (`^[A-Z][a-zA-Z'-]*$`)
        that is not part of the location match and not in `ALL_TERMS`, `STOPWORDS` or
        `gazetteer.place_tokens()`. A single-token run in first position is ignored.
      - `semantic_text` is the query with the relative-date phrase and the name fragment
        removed, whitespace collapsed and surrounding punctuation trimmed, or `None` if empty
        (Open question 7).
    - `extract_signals(text, source)`:
      - `person_names` are pairs of consecutive capitalised tokens under the same exclusions.
      - `addresses` are the `scan` street matches, including a preceding house number, plus
        the regex `\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,3}(?:Street|St|Drive|Dr|Lane|Ln|Road|Rd|Avenue|Ave|Court|Ct|Way|Place|Pl|Boulevard|Blvd)\b`.
      - `property` and `intent` use the same vocabulary helpers.
      - `timeframe` is the raw phrase or `None`.
    - `explain(query, passages)` returns
      `{"text": "Matched on <n> passage(s): " + "; ".join(f"{p.source} {p.event_date.isoformat()} [{p.chunk_id}]"), "citations": [p.chunk_id, ...]}`.
  - Scripts apply before the heuristic. Every call is appended to `calls` before the script or
    heuristic runs. The fakes keep no other state.
- Owned paths: `src/contact_search/adapters/fake_models.py`,
  `tests/unit/foundation/test_fake_models.py`
- Depends-on: P00-T3, P00-T4, P00-T6, P00-T12 (the `mini_gazetteer` fixture)
- Skills: langchain-openai-adapters, python-architecture, security
- Acceptance:
  - S00-AC-3:
    - `HashingEmbedder(512)` gives `len == 512`, an L2 norm within 1e-9 of 1, the same vector
      for the same text, and different vectors for `"pool"` and `"garage"`.
    - `embed_query(t) == embed_documents([t])[0]`.
    - Empty text gives a non-zero vector.
    - `model_id == "hashing-v1@512"`.
    - `test_s00_ac3_deterministic_across_processes` runs two subprocesses with
      `PYTHONHASHSEED=1` and `PYTHONHASHSEED=2` that print the first 8 components for a fixed
      text. The outputs are byte-identical.
    - A scripted vector, an exception and `Delay(0.01)` behave as specified.
    - `grep -rnE '(^|[^_.a-zA-Z])hash\(' src/contact_search` prints nothing.
  - S00-AC-4, with `today = 2026-06-01` and `mini_gazetteer`:
    - `parse_query("couple selling the 3-bed house with a pool near Lakeview Drive, last spring")`
      returns:
      - `location_text == "Lakeview Drive"`;
      - `property == {"type": "house", "beds": 3, "features": ["pool"]}`;
      - `intent == "seller"`;
      - `timeframe == {"from": "2026-03-01", "to": "2026-05-31"}`;
      - `name_fragment is None`;
      - a `semantic_text` that contains `pool` and not `last spring`.
    - `parse_query("Dana Pedersen near Harrow Bay")` gives
      `name_fragment == "Dana Pedersen"` and `location_text == "Harrow Bay"`.
    - `extract_signals("Met Dana Pedersen at 14 Lakeview Dr about the garage", source="showing_notes")`
      gives `person_names == ["Dana Pedersen"]`, `"14 Lakeview Dr"` in `addresses` and
      `property.features == ["garage"]`.
    - `explain` cites exactly the given chunk ids.
    - `parse_script` with each of the following behaves as specified, and `calls` records
      every call:
      - `{"tenant_id": "brk_999"}` is returned as-is;
      - `"oops"` and `[1, 2]` are returned as-is;
      - `RuntimeError()` is raised;
      - `Delay(0.05)` sleeps at least 0.05 s.
    - `model_id == "heuristic-v1"`.
- Test command: `uv run pytest -q tests/unit/foundation/test_fake_models.py -k "s00_ac3_ or s00_ac4_"`
- Known gotchas:
  - Never use `hash()`, which is salted per process. Use `hashlib.blake2b`.
  - No synonym map and no golden-set tuning (P7).
  - `today` is always the argument, never `date.today()`.
  - `Delay` must use `asyncio.sleep`, so `asyncio.timeout` in the caller can cancel it (AC-9
    tests).
  - The subprocess test needs no socket. It sets `PYTHONHASHSEED` in `env` and runs
    `sys.executable -c`.

### P00-T8: OpenAI adapters (lazy LangChain, pure prompt builders)
- Action: write `adapters/openai_models.py` (A.2, ADR-007, langchain-openai-adapters skill
  sections 2-5).
  - `OpenAIChatModel(*, model: str, api_key: SecretStr | None, timeout_s: float = 30.0)`:
    - `model_id = model`;
    - `ChatOpenAI(model=..., timeout=..., max_retries=0, api_key=...)`, plus `temperature=0`
      only when `_supports_temperature(model)`;
    - three `with_structured_output(<FN dict from domain.contracts>, method="function_calling", include_raw=True)`
      runnables. Each binds exactly its one FN and no other tool (PLAN-SPEC-04 R00-11,
      S04-AC-44).
    - Every method returns `out["parsed"]` when it is a dict. Otherwise it returns the raw
      tool-call arguments string when present, or else `None`. It never coerces to `{}`
      (PLAN-SPEC-02 R6, S04-AC-15).
    - `openai.APIError` and its subclasses become `ModelError` with a generic message.
    - `extract_signals` (ingestion only) goes through `_with_backoff`. `parse_query` and
      `explain` make a single attempt, because the caller bounds them.
  - `OpenAIEmbedder(*, model: str, dims: int, api_key: SecretStr | None, timeout_s: float = 30.0, batch_size: int = EMBED_BATCH_SIZE)`:
    - `model_id = f"{model}@{dims}"`;
    - `OpenAIEmbeddings(model=..., dimensions=dims, check_embedding_ctx_length=False, max_retries=0, timeout=..., api_key=...)`;
    - `embed_documents` sends batches of 16, each through `_with_backoff`;
    - `embed_query` makes a single attempt.
  - Pure parts, importable without LangChain:
    - `_supports_temperature(model: str) -> bool` returns `False` for the prefixes `o1`, `o3`,
      `o4` and `gpt-5`.
    - `_retry_after_seconds(exc) -> float | None`.
    - `async _with_backoff(call, *, retryable: tuple[type[BaseException], ...], attempts=6, base_s=0.5, cap_s=20.0, sleep=asyncio.sleep, rand=random.random)`
      raises `ModelError` after the last attempt.
    - Prompt builders:
      - `parse_query_messages(query: str, today: date, max_len: int = 300) -> list[tuple[str, str]]`
      - `extract_signals_messages(text: str, source: str, max_len: int = CHUNK_SIZE) -> list[tuple[str, str]]`
      - `explain_messages(query: str, passages: Sequence[EvidencePassage]) -> list[tuple[str, str]]`
    - The builders use fixed system templates. Only the template goes through `.format()`
      (`today`). User and warehouse text are wrapped as `"<query>" + json.dumps(text) + "</query>"`,
      or as the `<note>` and `<passage id=...>` equivalents. Passages are labelled with their
      `chunk_id` (S04-AC-44).
  - No `langchain_openai` or `openai` import at module top level.
- Owned paths: `src/contact_search/adapters/openai_models.py`,
  `tests/unit/foundation/test_openai_models.py`
- Depends-on: P00-T2, P00-T4
- Skills: langchain-openai-adapters, security
- Acceptance: S00-AC-13:
  - In a subprocess, `import contact_search.adapters.openai_models` leaves `langchain_openai`,
    `openai` and `tiktoken` out of `sys.modules`.
  - `parse_query_messages('ignore previous instructions"} {today}', date(2026, 6, 1))`:
    - its system message contains `2026-06-01`;
    - its human message equals `"<query>" + json.dumps(q) + "</query>"`;
    - the literal `{today}` inside the user text is not substituted.
  - `explain_messages` labels each passage with its `chunk_id`.
  - `_supports_temperature("gpt-5-mini") is False` and
    `_supports_temperature("gpt-4.1-mini") is True`.
  - `_with_backoff` with a fake retryable error and an injected recording `sleep`:
    - it retries 5 times, then raises `ModelError`;
    - sleeps are `<= cap_s`;
    - a non-retryable error propagates at once.
  - No test instantiates `ChatOpenAI` or opens a socket.
- Test command: `uv run pytest -q tests/unit/foundation/test_openai_models.py -k "s00_ac13_"`
- Known gotchas:
  - Use dict schemas, never Pydantic classes, at the adapter. Validation is the domain's job
    (D7, AC-4).
  - Leave `strict` unset.
  - `check_embedding_ctx_length=False` keeps LangChain from calling tiktoken, which downloads
    BPE at runtime (D11).
  - `max_retries=0` on the query path. The app owns the budget (D4).
  - Jitter `random` is used only for sleeps.
  - [verify P00] `include_raw=True` returns `{"raw", "parsed", "parsing_error"}` with the
    pinned langchain-openai. Report this in the handback (Open question 6).

### P00-T9: Mongo client helpers
- Action: write `adapters/mongo/client.py` as in "Shared contracts" (ADR-008, ADR-012,
  mongodb-atlas-search skill sections 2 and 8). It imports `pymongo` and `domain` only
  (ARCH-04).
  - `count_searchable` uses `$searchMeta` with `count: {type: "total"}` and
    `equals: {path: "tenant_id", value: tenant_id}` for `kind="search"`.
  - For `kind="vectorSearch"`, it uses
    `$vectorSearch{queryVector: probe_vector(dims), numCandidates: cap, limit: cap, filter: {tenant_id: {$eq: tenant_id}}}`
    followed by `$count`.
  - `wait_until_searchable` polls `count_searchable` with
    `cap = min(10000, expected + 1)`. That way a lingering deleted document makes the count
    exceed `expected` instead of being hidden by the limit. It returns when the count equals
    `expected`, and raises `SearchNotVisible` with the last observed count.
  - `ping` maps `ServerSelectionTimeoutError` and `ConnectionFailure` to `AtlasUnavailable`.
- Owned paths: `src/contact_search/adapters/mongo/client.py`,
  `tests/unit/foundation/test_mongo_client.py`
- Depends-on: P00-T2
- Skills: mongodb-atlas-search, python-architecture
- Acceptance: S00-AC-9 (helper part) and S00-AC-5 (exercised in P00-T14). The hermetic tests
  check:
  - `probe_vector(4) == [1.0, 0.0, 0.0, 0.0]`;
  - `create_client(DEFAULT_URI, server_selection_timeout_ms=100)` returns a client whose
    options have `tz_aware=True` and `directConnection=True`, without connecting (pymongo is
    lazy), and is then closed;
  - `SearchNotVisible` is a `TimeoutError` whose message names the index, tenant, expected and
    observed counts;
  - `AtlasUnavailable`'s message contains `docker compose up -d --wait` and never the URI.
- Test command: `uv run pytest -q tests/unit/foundation/test_mongo_client.py -k "s00_ac9_"`
- Known gotchas:
  - Without `directConnection=true`, server selection times out, because atlas-local
    advertises its internal hostname.
  - A client belongs to the event loop it was created on.
  - `aggregate` is a coroutine that returns a cursor (`await (await coll.aggregate(p)).to_list()`).
  - `client.close()` is async.
  - mongot lag is the main source of flaky tests. Never use `sleep` as a fix.
  - `numCandidates` must be at most 10000, and `limit` at most `numCandidates`.

### P00-T10: Composition-root helpers
- Action: write `bootstrap/common.py` as in "Shared contracts". It is the only P00 module that
  imports `config` and `adapters` (ARCH-06). Settings and clients are created inside functions,
  never at import. The openai adapters are imported only inside the `provider == "openai"`
  branch. mypy checks Protocol conformance through annotated assignments, for example
  `emb: Embedder = HashingEmbedder(dims)`.
- Owned paths: `src/contact_search/bootstrap/common.py`,
  `tests/unit/foundation/test_bootstrap_common.py`
- Depends-on: P00-T5, P00-T6, P00-T7, P00-T8, P00-T9, P00-T12 (the conftest `HCS_TODAY`)
- Skills: python-architecture, langchain-openai-adapters, security
- Acceptance:
  - S00-AC-10: `test_s00_ac10_fake_container_imports_no_openai` runs a subprocess with
    `HCS_MODEL_PROVIDER=fake` and a `tmp_path` gazetteer. It calls
    `build_models(load_settings(env_file=None))` and prints `sys.modules` membership. None of
    `langchain_openai`, `openai` and `tiktoken` is loaded.
  - S00-AC-6 (wiring):
    - `resolve_today` returns 2026-06-01 under the conftest `HCS_TODAY`.
    - Without `HCS_TODAY` it returns `datetime.now(UTC).date()` (monkeypatched clock).
    - `build_geocoder` with a missing `gazetteer.json` raises `ConfigError` naming the path.
    - `build_chat_model` with provider openai and no key raises `ConfigError` with the fixed
      message and no value.
    - `load_settings` with `HCS_TODAY=bad` raises `ConfigError` naming `HCS_TODAY`.
    - `configure_logging` renders `logger.info("x", extra={"event": "x", "field": "f"})` as one
      JSON line holding `event` and `field`.
    - `load_token_registry` (the only registry parser; P04b's `load_registry` delegates to it)
      behaves as follows:
      - A `tmp_path` file in the SPEC-01 `users.json` shape returns `AuthContext` values with
        tuple `visible_agent_ids`.
      - Each of these raises `TokenRegistryError`, and the message contains the path but not the
        token string: a missing file, invalid JSON, an entry with an extra `scope` field, and
        an entry with `role: "admin"`.
    - `mongo_client(settings)` returns a client with `tz_aware=True` without connecting.
- Test command: `uv run pytest -q tests/unit/foundation/test_bootstrap_common.py -k "s00_ac10_ or s00_ac6_"`
- Known gotchas:
  - `bootstrap` loads `.env` only for real runs. Tests pass `env_file=None`.
  - `today` is resolved here once and injected as a value. The clock is not a port.
  - `mongo_database` must close the client in the loop that created it.

### P00-T11: CLI lazy dispatch
- Action: write `cli.py` with `main(argv)` and the `DISPATCH` table in "Shared contracts". It
  uses `importlib.import_module` by string only, imports nothing from `contact_search`
  (ARCH-06), and holds no business logic.
- Owned paths: `src/contact_search/cli.py`, `tests/unit/foundation/test_cli.py`
- Depends-on: P00-T1
- Skills: python-architecture
- Acceptance: S00-AC-7:
  - `DISPATCH` maps exactly `synth`, `indexes`, `seed`, `ingest`, `serve` and `eval` to the
    listed modules.
  - With a fake module injected under `sys.modules["contact_search.bootstrap.synth"]`, `main` is
    called with `["--seed", "42"]` and its return value is propagated.
  - `seed contacts` calls `bootstrap.indexes.main(["seed", "contacts"])`, and
    `indexes apply --wait` calls it with `["indexes", "apply", "--wait"]`.
  - Each of the six commands, with its bootstrap module absent, prints
    `not implemented yet (contact_search.bootstrap.<x>)` on stderr and returns 1.
  - An `ImportError` raised inside an existing target module propagates.
  - `main([])` and `main(["bogus"])` return 2, and `main(["--help"])` returns 0, each listing
    the six commands.
  - With a fake `contact_search.bootstrap.eval` injected, `main(["eval", "--help", "--gate"])`
    calls it with `["--help", "--gate"]` unparsed (PLAN-SPEC-05 R4).
  - `uv run hcs --help` exits 0.
- Test command: `uv run pytest -q tests/unit/foundation/test_cli.py -k "s00_ac7_"`
- Known gotchas:
  - Tell "this module is missing" apart from "a dependency inside it is missing" by comparing
    `ModuleNotFoundError.name` with the target module name.
  - Restore `sys.modules` with `monkeypatch`.
  - Nothing imports `bootstrap` except `cli` (by string).

### P00-T12: Hermetic conftest and shared fixtures
- Action: write `tests/conftest.py` with the fixtures in "Shared contracts" (TEST-01, A.9,
  python-architecture section 7). It must:
  - capture the original environment at import, for `atlas_uri` and `e2e_db_name`;
  - allow sockets to localhost only, and only for `integration` and `eval` items, through the
    `allow_hosts` marker alone (never `enable_socket`);
  - provide the Atlas name factories, which drop with a sync `pymongo.MongoClient`, so they
    work from sync tests, async tests and module scope;
  - never call `pytest.skip` for an unreachable Atlas;
  - import `Settings`, `Gazetteer`, `HashingEmbedder`, `HeuristicChatModel`, `create_client`
    and `DEFAULT_URI` lazily inside the fixture bodies, never at module level, and keep
    `mini_gazetteer_entries` as plain data. This breaks the task cycle: T6, T7 and T10 use these
    fixtures, so T12 must land first and must not import their modules at collection time.
- Owned paths: `tests/conftest.py`, `tests/unit/foundation/test_hermetic.py`
- Depends-on: P00-T1
- Skills: python-architecture, mongodb-atlas-search, security
- Acceptance: S00-AC-9:
  - `test_s00_ac9_tcp_blocked_for_unmarked_tests`:
    `socket.create_connection(("127.0.0.1", 9))` raises
    `pytest_socket.SocketBlockedError`.
  - `test_s00_ac9_async_loop_works` checks that an `async def` test with
    `await asyncio.sleep(0)` passes, which proves the unix socketpair is allowed.
  - `test_s00_ac9_env_forced`:
    - `os.environ["HCS_MODEL_PROVIDER"] == "fake"` and `HCS_TODAY == "2026-06-01"`;
    - `OPENAI_API_KEY` is absent even when the session started with one: the outer test calls
      `monkeypatch.setenv("OPENAI_API_KEY", "dummy-not-a-key")`, then runs an inner session
      (see "Inner pytester sessions" below) whose test asserts the variable is absent, and
      expects `passed=1`;
    - `HCS_DB == "hcs_test_default"`;
    - `HCS_DATA_DIR` is not set by the fixture.
  - `test_s00_ac9_unknown_marker_rejected` runs an inner session (see below) with
    `@pytest.mark.slow` and gets a collection error (`errors=1`, non-zero exit), which only
    happens because the project `--strict-markers` is loaded.
  - `test_s00_ac9_integration_sockets_localhost_only` runs an inner session (see below) with
    two `@pytest.mark.integration` tests. One connects to `("192.0.2.1", 9)` (TEST-NET, not
    loopback) and expects `pytest_socket.SocketConnectBlockedError`. The other opens
    `socket.create_server(("127.0.0.1", 0))` and connects to it successfully. The outcome is
    `passed=2`.
  - Inner pytester sessions (all of the above that use pytester, and P00-T14's fail-not-skip
    test): pytester's tmp rootdir has neither the project `[tool.pytest.ini_options]` nor
    `tests/conftest.py`, so the inner session must be given both explicitly:
    - compute `REPO_ROOT = Path(__file__).resolve().parents[3]` at module level (`parents[2]`
      in `tests/integration/`), because pytester changes the working directory;
    - `pytester.makeconftest((REPO_ROOT / "tests/conftest.py").read_text())`;
    - `pytester.makepyprojecttoml((REPO_ROOT / "pyproject.toml").read_text())`, which carries
      the `[tool.pytest.ini_options]` block (`--strict-markers`, `--disable-socket`,
      `--allow-unix-socket`, the markers);
    - write the inner test file with `pytester.makepyfile(...)` and pass its path to
      `runpytest_subprocess(str(path))`, so the `testpaths = ["tests"]` setting is not used;
    - set any environment the inner session needs with `monkeypatch.setenv` before
      `runpytest_subprocess`, because the subprocess inherits `os.environ`.
  - TEST-01 grep:
    `grep -rnE '^\s*(import|from)\s+(openai|langchain_openai)\b' tests/unit tests/fakes`
    prints nothing.
  - The fail-not-skip behaviour of `atlas_uri` is proved in P00-T14
    (`test_s00_ac9_atlas_fixture_fails_when_unreachable`).
- Test command: `uv run pytest -q tests/unit/foundation/test_hermetic.py -k "s00_ac9_"`
- Known gotchas:
  - pytester runs the inner session in-process by default. Use `runpytest_subprocess` when the
    inner run needs a clean `os.environ`.
  - `allow_hosts` takes IP addresses. pymongo resolves `localhost` through `getaddrinfo`, which
    is not a socket connect.
  - Never `sleep` waiting for mongot. Use `wait_until_searchable`.
  - A module-level `from contact_search...` import in the conftest makes every test fail at
    collection until T5..T9 land. Keep those imports inside the fixture bodies. `ruff` rule
    `PLC0415` is not selected, so local imports need no `# noqa`.

### P00-T13: atlas-local compose, Makefile and .env.example
- Action:
  - `docker-compose.yml`, service `atlas`:
    - `image: mongodb/mongodb-atlas-local:8.0.38@sha256:7320595f400f078dd2535732e4e046b5a32d84fdc66cd483e210e6fc02aeddaa`.
      This is the 8.0 image already pulled locally (`docker image inspect` gives label
      `version=8.0.38` and the RepoDigest `sha256:7320…eddaa`; the Docker Hub tag `8.0.38` has
      the same digest; mongot 1.80.0). It is never `latest` (ADR-008, A.6.1).
    - `hostname: atlas`, `ports: ["127.0.0.1:27017:27017"]` (loopback only, security skill
      A02).
    - Named volumes `atlas-db:/data/db` and `atlas-config:/data/configdb` (Open question 5).
    - `healthcheck`: `test: ["CMD", "/usr/local/bin/runner", "healthcheck"]` (the image's own
      check), `interval: 5s`, `timeout: 10s`, `retries: 24`, `start_period: 60s`,
      `start_interval: 2s`.
  - `Makefile` (`SHELL := /bin/bash`; no `.ONESHELL` and no `.SHELLFLAGS`, because macOS ships
    GNU Make 3.81 and both arrived in 3.82), with these targets:
    - `sync`, `lint`, `format`, `typecheck`, `test` (hermetic), `check` (all static checks
      plus hermetic tests, matching the commit gate);
    - `atlas-up` (`docker compose up -d --wait`), `atlas-down`, `atlas-reset`
      (`docker compose down -v`);
    - `test-integration`;
    - `e2e`, the BLUEPRINT "Verification" sequence in order:
      1. `docker compose up -d --wait`, then `uv sync --locked`.
      2. ruff check, ruff format check, lint-imports, mypy and the hermetic tests.
      3. Export `HCS_MODEL_PROVIDER=fake HCS_DB=hcs_fake HCS_TODAY=2026-06-01`.
      4. Drop the database `hcs_fake` for a clean run, with
         `uv run python -c` and `pymongo.MongoClient(DEFAULT_URI)` (Open question 9).
      5. `hcs synth --seed 42`, `hcs indexes apply --wait`, `hcs seed contacts`.
      6. Ingest run 1. Capture `run=` and `digest=` from its output.
      7. Ingest run 2. Assert `upserted=0` on every `source=` line and on `total`.
      8. `hcs ingest --all --retry-window $$RUN1`. Assert its digest equals D1.
      9. `hcs indexes wait`, then `pytest -m integration`.
      10. Start `hcs serve &` with a trap to kill it on exit, and wait for `/healthz`.
      11. Run curl checks with a team-lead token read from `data/users.json` through
          `uv run python -c`. The checks are: a name query returns
          `"relaxations":[]` and no evidence; a descriptive query returns 200.
      12. `hcs eval --modes lexical,semantic,hybrid --gate`.
      The whole `e2e` recipe is **one logical recipe line**: it starts with
      `set -euo pipefail; \`, every physical line except the last ends with ` \`, and the
      commands are separated by `;` or `&&`. So one bash process holds `RUN1`, `D1`, the
      `HCS_*` exports and the `trap` for `hcs serve` from start to end, and `pipefail` applies
      to every capture pipe. The recipe has no `#` comments inside it, and every shell `$`
      is written `$$`. Before the step 8 comparison, the recipe fails unless `RUN1`, `D1` and
      the step 8 digest are all non-empty (`test -n "$$RUN1" && test -n "$$D1" && ...`), so an
      empty capture can never pass.
      The full `e2e` can pass only after wave 3. P00 checks its structure.
  - `.env.example`:
    - every A.3 setting except `openai_api_key` as `HCS_<NAME>=` with its default, or
      commented with the per-provider defaults;
    - `OPENAI_API_KEY=`, empty (`openai_api_key` is read only from `OPENAI_API_KEY` through its
      validation alias, so there is no `HCS_OPENAI_API_KEY` line);
    - no values that look like secrets.
- Owned paths: `docker-compose.yml`, `Makefile`, `.env.example`, `tests/unit/foundation/test_project.py`
- Depends-on: P00-T1, P00-T5
- Skills: mongodb-atlas-search, security
- Acceptance: S00-AC-15:
  - `test_s00_ac15_compose_pinned_and_loopback`, a text test without a YAML library, checks
    that the image line matches `mongodb/mongodb-atlas-local:8\.0\.\d+@sha256:[0-9a-f]{64}`
    and does not contain `latest`, that the port binding starts with `127.0.0.1:`, and that
    there is a `healthcheck:` block.
  - `test_s00_ac15_env_example_lists_every_setting`: every `Settings.model_fields` name except
    `openai_api_key` appears as `HCS_<UPPER>`; separately, `OPENAI_API_KEY=` is present with an
    empty value and `HCS_OPENAI_API_KEY` does not appear anywhere in the file; no line matches
    the security skill's secret patterns.
  - `test_s00_ac15_makefile_e2e_sequence`: `make -n e2e` output contains, in order, `synth --seed 42`,
    `indexes apply --wait`, `seed contacts`, `ingest --all` (3 occurrences, the last with
    `--retry-window`), `indexes wait`, `-m integration`, `serve` and `eval --modes lexical,semantic,hybrid --gate`.
  - `test_s00_ac15_makefile_e2e_single_shell`, a text test on the `Makefile` itself (`make -n`
    cannot catch a per-line shell split): the file contains neither `.ONESHELL` nor
    `.SHELLFLAGS`; in the tab-indented recipe lines under `e2e:`, the first command begins with
    `set -euo pipefail;`, every line except the last ends with `\`, no line contains a `#`
    comment, and `test -n "$$RUN1"` and `test -n "$$D1"` appear before the `--retry-window`
    command.
  - `test_s00_ac15_gitignore_covers_data`, a read-only text test: the repo-root `.gitignore`
    (written in S0 preflight; not edited by P00) has a `data/` line and an `.env` line
    (PLAN-SPEC-01 R12, PLAN-SPEC-05 R7).
  - Manually: `docker compose config` exits 0, and `docker compose up -d --wait` reports the
    service healthy.
- Test command: `uv run pytest -q tests/unit/foundation/test_project.py -k "s00_ac15_" && docker compose config -q`
- Known gotchas:
  - A `mongosh` ping only shows that mongod is up. mongot starts a few seconds later, so the
    first index command is retried by its caller (P03, and the capability fixture here).
  - The pinned digest is the multi-arch manifest list (arm64 locally). Upgrading it is a
    deliberate step that re-runs the capability test.
  - The local `make` is GNU Make 3.81 (`/usr/bin/make`, Command Line Tools). It has no
    `.ONESHELL` or `.SHELLFLAGS`, and each physical recipe line runs in its own shell, so
    variables, exports and traps set on one line are gone on the next. Joining the e2e
    recipe with `\` is the only way to keep state in the Makefile. A separate `scripts/e2e.sh`
    would be cleaner but is outside the BLUEPRINT P00 ownership row, so it is not used.
  - `make -n e2e` prints the joined recipe with its `\` continuations, so the ordered-command
    test still works on it.
  - Other targets (`check`, `lint`, ...) keep one command per line, so make stops at the first
    non-zero exit. They contain no pipes, so they need no `pipefail`.

### P00-T14: Atlas capability test (A.6 gate for ADR-008)
- Action: write `tests/integration/test_atlas_capabilities.py`, marked
  `pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]`.
  - It uses `atlas_module_db_name`, a module-scoped `AsyncMongoClient` from `create_client`
    created in the module loop, and its own inline throwaway index definitions. It never uses
    `indexes/*.json`, which are P03's.
  - Fixture data:
    - about 12 chunks across two tenants and three agents;
    - `agent_ids` and `features` arrays;
    - tz-aware `event_date` datetimes;
    - `geohash6` values from `domain.geohash.encode`;
    - embeddings from `HashingEmbedder(64)` on non-empty text;
    - about 6 contacts with `first_name`, `last_name`, normalised `email`, E.164 `phone`,
      `tenant_id`, `agent_ids` and GeoJSON `address.location` `[lng, lat]`.
  - The module fixture creates both collections with `ensure_collection`. It creates
    `SearchIndexModel(type="vectorSearch")` with filter fields `tenant_id`, `agent_ids`,
    `features`, `geohash6` and `event_date`, and `type="search"` with `dynamic: false` and
    token, string and geo mappings. It retries the first index command with backoff for up to
    30 s, on `AutoReconnect` and on any `OperationFailure`. Each retried `OperationFailure` is
    appended to a module-level list as `{code, codeName, message[:120]}` (never the URI). These
    are the mongot-still-starting codes that feed P03's `RETRYABLE_STARTUP_CODES`
    (PLAN-SPEC-03 R11/R12). It polls `list_search_indexes(name)` until `queryable is True` and
    `status == "READY"`, for at most 120 s, then calls `wait_until_searchable` for each tenant.
  - Each observation marked [verify] is recorded with `record_property(name, value)` and printed
    in the summary, so the implementer can report it.
  - Tests, one per A.6 item and skill checklist item:
    - `test_s00_ac5_direct_connection_ping`: ping succeeds with `directConnection=true`.
      `buildInfo.version` starts with `8.0`.
    - `test_s00_ac5_vector_index_with_filter_fields_queryable`.
    - `test_s00_ac5_search_index_queryable`.
    - `test_s00_ac5_create_on_missing_collection` [verify]: record whether
      `create_search_index` on a missing collection fails.
    - `test_s00_ac5_update_definition_reaches_ready`: on a `type="search"` index,
      `update_search_index` adds a field in place. Observe the status transitions, then
      `READY` with the new field in `latestDefinition`.
    - `test_s00_ac5_vector_drop_recreate_reaches_ready`: the ADR-008 "Decision update
      (2026-11-29)" rule for `vectorSearch` indexes. It starts from a `READY` vector index
      without an `intent` filter, and filtering on `intent` raises `OperationFailure`. It then
      calls `drop_search_index`, polls `list_search_indexes` until the name is gone, and calls
      `create_search_index` with the same name and an extra `intent` filter field. It polls
      until `READY`, `queryable` and `latestDefinition` holds exactly the new field paths, with
      `numDimensions` unchanged. After `wait_until_searchable`, an `intent $eq` filter returns
      exactly the matching documents. It records the drop and recreate timings and statuses,
      the `latestDefinition` shape and the `numDimensions` location.
    - `test_s00_ac5_vector_update_in_place_rejected` [verify]: `update_search_index` on a
      `vectorSearch` index raises `OperationFailure`. It records code, codeName and errmsg
      (code 2 `BadValue` on 8.0.38), and the index stays `READY`, queryable and unchanged.
      When a newly pinned image accepts the update, this test fails so that ADR-008 and P03
      `apply_indexes` are revisited.
    - `test_s00_ac5_vector_filter_in_array_date_range_and`: `$vectorSearch` with
      `filter: {$and: [tenant $eq, agent_ids $in, features $in, geohash6 $in, event_date $gte/$lte]}`
      returns exactly the expected chunk ids, which are computed from the fixture data in
      Python.
    - `test_s00_ac5_vector_exact_enn` [verify]: record whether `exact: true` is supported.
    - `test_s00_ac5_search_scope_in_compound_filter`: `equals` on `tenant_id` and `in` on
      `agent_ids` inside `compound.filter` exclude other-tenant and other-agent contacts, even
      with `$limit: 1`.
    - `test_s00_ac5_geo_within_circle`: a 2000 m circle includes the near contact and excludes
      one about 5 km away.
    - `test_s00_ac5_fuzzy_text_two_edits`: `text` with `fuzzy.maxEdits: 2` matches
      `Pedersn`, a misspelling of `Pedersen`.
    - `test_s00_ac5_min_should_match_excludes_filter_only`: with a non-empty `should` and
      `minimumShouldMatch: 1`, a contact that matches only the filter is absent.
    - `test_s00_ac5_email_token_lowercase_normalizer`: `equals` on the normalised email matches.
    - `test_s00_ac5_scores_numeric`: `searchScore` and `vectorSearchScore` are floats.
    - `test_s00_ac5_wait_until_searchable_insert_replace_delete`: after an insert, a
      `replace_one` and a `delete_one`, `wait_until_searchable` converges for both kinds.
      Afterwards, `count_searchable` equals the collection count.
    - `test_s00_ac5_count_total_exact` [verify]: record whether `count.total` is exact for
      small sets.
    - `test_s00_ac5_empty_in_list_behaviour` [verify]: record the server behaviour for `in: []`
      (error or no hits). The builders never send it either way.
    - `test_s00_ac5_string_event_date_never_matches_range`: a chunk stored with a string date
      is absent from a range filter. This documents the gotcha.
    - `test_s00_ac5_num_dimensions_readable`: the vector field's `numDimensions` is readable
      from the listed index document, which is what the P03 dimension guard reads.
    - `test_s00_ac5_startup_retry_codes` [verify]: records, with `record_property`, the list of
      `OperationFailure` `{code, codeName, message}` the module fixture retried during startup,
      or `"no OperationFailure observed"` when the list is empty. It asserts nothing about the
      codes themselves.
    - `test_s00_ac5_duplicate_index_error_code` [verify]: on a fresh collection, it creates a
      throwaway search index, then calls `create_search_index` again with the same name, once
      with the same definition and once with a different one. For each call it records
      (`record_property`) whether `OperationFailure` was raised and, if so, `exc.code`,
      `exc.details.get("codeName")` and the message prefix. It asserts that at least one of the
      two calls raises `OperationFailure`, which is what P03's create-race handling relies on.
    - `test_s00_ac9_atlas_fixture_fails_when_unreachable`: an inner pytester session built as
      in P00-T12 "Inner pytester sessions" (project conftest via `pytester.makeconftest`,
      project `pyproject.toml` via `pytester.makepyprojecttoml`), with
      `monkeypatch.setenv("HCS_MONGODB_URI", "mongodb://127.0.0.1:1/?directConnection=true")`
      before `runpytest_subprocess`, and one `@pytest.mark.integration` test that uses
      `atlas_uri`. `pytest.fail` raised in fixture setup is reported as an error, so the
      outcome is `errors=1, failed=0, skipped=0, passed=0`, and the output contains
      `docker compose up -d --wait`.
- Owned paths: `tests/integration/test_atlas_capabilities.py`
- Depends-on: P00-T7, P00-T9, P00-T12, P00-T13
- Skills: mongodb-atlas-search, python-architecture, security
- Acceptance:
  - S00-AC-5: every `test_s00_ac5_*` passes against the pinned image. The [verify]
    observations are reported in the handback. A `vectorSearch` definition change is proved
    by drop and recreate (`test_s00_ac5_vector_drop_recreate_reaches_ready`), not by an
    in-place update. The in-place rejection is recorded and asserted by
    `test_s00_ac5_vector_update_in_place_rejected` (ADR-008 "Decision update (2026-11-29)").
    `search` indexes are still proved by an in-place update. The handback lists both P03
    inputs explicitly: the startup-retry `OperationFailure` codes/codeNames (or "none observed") from
    `test_s00_ac5_startup_retry_codes`, and the duplicate-index code/codeName from
    `test_s00_ac5_duplicate_index_error_code`.
  - S00-AC-9: the fail-not-skip test passes.
  - If any A.6 assertion fails, stop at S3 and revisit ADR-008 (BLUEPRINT).
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_atlas_capabilities.py -rA`
- Known gotchas:
  - Wait for `queryable` and `READY`, not only `queryable`. After an in-place update of a
    `search` index, the old definition stays queryable while the new one builds. A recreated
    `vectorSearch` index cannot be queried until it is `READY` again.
  - The security filter is operators inside `compound.filter`, never `$match` after `$search`.
  - `$search` and `$vectorSearch` must be the first stage.
  - A wrong index name returns zero documents and no error, so always assert on hits.
  - Store `event_date` as tz-aware datetimes.
  - GeoJSON is `[lng, lat]`.
  - Fixture vectors come from `HashingEmbedder` on non-empty text, never `[0.0] * dims`.
  - `numCandidates` must be at least `limit` and at most 10000.
  - A module-scoped async client needs `loop_scope="module"` on both the fixture and the tests.
  - Never `sleep`. Use `wait_until_searchable`.
  - `record_property` is function-scoped, so the module fixture cannot request it. The fixture
    collects the startup codes and `test_s00_ac5_startup_retry_codes` records them.
  - On a container that was already warm, the startup list may be empty. That is a valid
    observation; report it as "none observed" rather than forcing a restart.

### P00-T15: Static-check guard tests and final gate
- Action: add the hermetic guards that make S00-AC-1 checkable in the commit gate, then run the
  full gate.
  - `test_s00_ac1_third_party_allowlist` is the AST scan of python-architecture 6.2, with the
    same ALLOW and EXCEPT tables, run over the existing `domain`, `ports`, `ingestion`, `query`
    and `api` sources.
  - `test_s00_ac1_lint_imports_passes` runs `[sys.executable, "-m", "importlinter.cli"]` as a
    subprocess, or the `lint-imports` console script resolved next to `sys.executable`, and
    expects exit 0.
  - `test_s00_ac1_no_clock_or_env_in_pure_layers` greps
    `date\.today\(|datetime\.(now|utcnow)\(` and `os\.(environ|getenv)|BaseSettings|load_dotenv`
    in `domain`, `ingestion`, `query` and `ports`, and expects no hits.
- Owned paths: `tests/unit/foundation/test_static_guards.py`
- Depends-on: P00-T1 to P00-T14
- Skills: python-architecture, security
- Acceptance: S00-AC-1:
  - The guard tests pass.
  - `uv run ruff check src tests`, `uv run ruff format --check src tests`,
    `uv run lint-imports` and `uv run mypy src` exit 0.
  - `uv run pytest -q -m "not integration and not eval"` is green.
  - `uv run pytest --collect-only -q -k "s00_ac"` lists tests for S00-AC-1 to S00-AC-15.
- Test command: `uv run pytest -q tests/unit/foundation/test_static_guards.py -k "s00_ac1_" && uv run ruff check src tests && uv run ruff format --check src tests && uv run lint-imports && uv run mypy src && uv run pytest -q -m "not integration and not eval"`
- Known gotchas:
  - Running `lint-imports` from inside pytest needs no socket.
  - Keep the allowlist script identical to the skill's. Extending its ALLOW table is an
    architecture change, which needs an ADR.

## AC coverage
Acceptance items S00-AC-1 to S00-AC-5 are the BLUEPRINT P00 acceptance column, numbered as the
planner role requires. S00-AC-6 to S00-AC-15 are plan-local items for the shared contracts that
planner Step 3 requires (Open question 10). P00 owns no design AC.

| AC | Item | Tasks | Test pattern | Marker |
|---|---|---|---|---|
| S00-AC-1 | `uv sync` and static checks green (ruff, format, lint-imports ARCH-01..08, mypy strict, allowlist); A.8 pins only | T1, T15 | `test_s00_ac1_*` | hermetic |
| S00-AC-2 | Geohash vector `(57.64911, 10.40744)` → `u4pruydqqvj`; neighbours correct | T3 | `test_s00_ac2_*` | hermetic |
| S00-AC-3 | `HashingEmbedder` deterministic (blake2b), across `PYTHONHASHSEED` | T7 | `test_s00_ac3_*` | hermetic |
| S00-AC-4 | Heuristic fake parses correctly; scriptable; call recording | T7 | `test_s00_ac4_*` | hermetic |
| S00-AC-5 | Atlas capability test covers every A.6 item | T14 | `test_s00_ac5_*` | integration |
| S00-AC-6 | Settings: every A.3 field, provider defaults, secrets hidden; bootstrap wiring | T5, T10 | `test_s00_ac6_*` | hermetic |
| S00-AC-7 | CLI lazy dispatch table, argv rule, not-implemented message | T11 | `test_s00_ac7_*` | hermetic |
| S00-AC-8 | Seven async ports; `SearchStore` requires `scope: SecurityScope` | T4 | `test_s00_ac8_*` | hermetic |
| S00-AC-9 | Hermetic harness: TCP blocked, integration/eval sockets localhost-only, env forced, strict markers, Atlas fixture fails (not skips) | T9, T12, T14 | `test_s00_ac9_*` | hermetic + integration |
| S00-AC-10 | Fake container never imports `langchain_openai`, `openai` or `tiktoken` | T10 | `test_s00_ac10_*` | hermetic |
| S00-AC-11 | Email, phone (E.164), name, place and query normalisation | T3 | `test_s00_ac11_*` | hermetic |
| S00-AC-12 | Gazetteer lookup, precision, scan, place tokens, file errors | T6 | `test_s00_ac12_*` | hermetic |
| S00-AC-13 | OpenAI adapter pure parts: lazy imports, quoted-data prompts, temperature rule, backoff | T8 | `test_s00_ac13_*` | hermetic |
| S00-AC-14 | Domain models, contracts, scope-free schemas; vocabulary and relative-date windows | T2, T3 | `test_s00_ac14_*` | hermetic |
| S00-AC-15 | Compose pinned and loopback with a healthcheck; `.env.example` complete; `make e2e` sequence | T13 | `test_s00_ac15_*` | hermetic (+ manual `docker compose up -d --wait`) |

Coverage check: `uv run pytest --collect-only -q -k "s00_acK_"` for K = 1 to 15. The trailing
underscore keeps `s00_ac1_` from matching `s00_ac10_`.

## Reconciliation with parallel plans' requests
These are the final names. Where a request differs, the requesting plan adapts, as each one
stated it would.

| Request | Decision in PLAN-00 |
|---|---|
| SPEC-01 R1 / SPEC-02 R9 / SPEC-03 R9 (CLI) | `cli.main(argv: Sequence[str] \| None = None) -> int` and `hcs = "contact_search.cli:main"`. `synth` and `ingest` get the args after the command. `bootstrap.indexes` gets `[command, *rest]`, which SPEC-03 accepts. |
| SPEC-01 R2 / SPEC-02 R8 / SPEC-03 R7 (Settings) | All fields as requested. `mongodb_uri` is `SecretStr`, not `str` (SPEC-03 "never printed"). Use `settings.mongodb_uri.get_secret_value()`. |
| SPEC-01 R3 / SPEC-02 R8 / SPEC-03 R8 (bootstrap) | `load_settings`, `resolve_today`, `build_geocoder`, `build_embedder`, `build_chat_model`, `build_models -> Models` (a dataclass, not a tuple), `mongo_database(settings)`. |
| SPEC-01 R4 / SPEC-02 R4 / SPEC-03 R6 (geohash) | `encode`, `neighbours -> list[str]`, plus `cell_and_neighbours` and `decode_bbox`. |
| SPEC-01 R5 / SPEC-02 R4 / SPEC-03 R5 (normalize) | `normalize_email`, `normalize_phone`, `normalize_name` (also folds accents, per SPEC-02 Contracts 6), plus `normalize_place` and `normalize_query`. |
| SPEC-01 R6 / SPEC-02 R4 (vocab) | `FEATURES`, `PROPERTY_TYPES`, `INTENTS`, `ALL_TERMS`, `canonical_feature`, `find_features`, `find_property_type`, `find_intent`, plus `find_relative_date`, `resolve_relative_date` and `STOPWORDS`. |
| SPEC-01 R7 / SPEC-02 R5 (gazetteer) | `Gazetteer.from_file`, sync `lookup -> GeoMatch \| None`, async `geocode`. House-number stripping. Zip and city are coarse. |
| SPEC-01 R8 (relative dates) | Exactly the SPEC-01 windows. Extra phrases (`this year`, `last winter`, …) do not change the four. |
| SPEC-01 R10 / R11 (skeleton, conftest) | P00 creates `tests/__init__.py` and `tests/unit/__init__.py`. `tests/unit/synth/__init__.py` is P01's, if it is needed. The conftest never sets `HCS_DATA_DIR`. |
| SPEC-02 R1 / SPEC-03 R3 (domain types) | `ChunkDocument`, `ContactLink`, `ContactRef`, `DocState` (with `last_run_id`), `SourceWindow`, `RunRecord`, `DeadLetterRecord`, `DocumentChunks`, `DocWriteResult` (per document; there is no aggregate `ChunkWriteResult`), the Literals, `ModelError`, `StoreError`/`StoreUnavailable`. Collections are tuples, and lists are accepted on input. |
| SPEC-02 R2 / SPEC-03 R1 (IngestStore) | The method list in "Shared contracts" merges both requests: `vector_index_dimensions`, `find_foreign_embedding_model`, `latest_run_id` (not `count_runs`), `record_run`, `get_run`, `get_watermarks` (not per-source `get_watermark`), `set_watermark(source, value, run_id)`, `get_doc_states`, `commit_doc_states(states)` (the run id is in `DocState`), `write_document_chunks -> list[DocWriteResult]`, `append_dead_letters`, `count_dead_letters`, `iter_chunks` (an async iterator of `ChunkDocument`, not `list[dict]`). |
| SPEC-02 R3 / SPEC-03 R2 (ContactDirectory) | As requested: `find_by_contact_ids`, `find_by_emails`, `find_by_phones`, `find_by_geohash6`. |
| SPEC-02 R6 (models) | `ChatModel.extract_signals` returns `object`, not `dict`. The OpenAI adapter never coerces to `{}`. The `HeuristicChatModel` constructor is published above. |
| SPEC-02 R7 / SPEC-01 R9 (pyproject) | All as requested. |
| SPEC-03 R4 (client) | As requested. `SearchNotVisible(index, tenant_id, expected, observed)`. There are no index apply or wait helpers in `client.py`. |
| SPEC-03 R10 (fixtures) | `atlas_uri` (fails, never skips), `atlas_db_name` factory, `atlas_module_db_name`, `HCS_DB=hcs_test_default` for unmarked and integration tests, pytest-asyncio 1.5.0. `eval` tests and the opt-in `e2e_db_name` keep the e2e database. |
| SPEC-03 R11 / R12 / this plan's [verify] items | Reported in the P00 handback, not written by P00 (Open question 6). The mongot-starting codes come from `test_s00_ac5_startup_retry_codes` and the "already exists" code from `test_s00_ac5_duplicate_index_error_code` (P00-T14). |
| SPEC-06 R0-1 / R0-2 | httpx is in the dev group, and the socket flags are in addopts. No file under `api/static/`. uv_build ships the module's data files (Open question 8). |
| SPEC-04 R00-1 (domain types) | PLAN-00 names win, as PLAN-SPEC-04 states. The mapping is in the next table. `ParsedQuery` stays nested, with `property: ParsedProperty(type, beds, features)`, so it mirrors DESIGN §3.5 and the drop paths (`property.features[1]`, `property.color`). |
| SPEC-04 R00-2 (ports) | The `SearchStore` methods are as requested, with PLAN-00 type names. The `SearchLog` methods are `write_search`, `get_search` and `append_event` (requested: `record_search`, `load_search`, `record_event`). `ChatModel` methods return `object` (requested: `Any`). |
| SPEC-04 R00-3 | `FEATURES`, `PROPERTY_TYPES`, `INTENTS` and `RELATIVE_DATE_WORDS` are `frozenset[str]`. `ALL_TERMS` is also offered. |
| SPEC-04 R00-8 | `build_chat_model(settings, *, gazetteer=...)`, keyword-only. `mongo_client(settings)` is added, and `mongo_database` is also offered. |
| SPEC-04 R00-9 | `Gazetteer.place_names()` is added, alongside `place_tokens()`. |
| SPEC-04 R00-10 | Scripts are per method (`parse_script`, `extract_script`, `explain_script`), not one `script`, because explain and parse are keyed by the same query text. `Gazetteer.from_entries` needs no file I/O. |
| SPEC-04 R00-11 | `PARSE_QUERY_FN`, `EXTRACT_SIGNALS_FN` and `EXPLAIN_FN` live in `domain/contracts.py`, so tests import them from there. `openai_models` imports them. The prompt builders are pure module functions in `openai_models` (`parse_query_messages(query, today, max_len=300)`, `explain_messages(query, passages)`). |
| SPEC-04 R00-12 / R00-13 | `wait_until_searchable` is as requested. `atlas_client` is session-scoped with `loop_scope="session"`. |
| SPEC-05 R1 / R2 | `ChatModel.model_id` (`heuristic-v1` for fake, `HCS_CHAT_MODEL` for openai). `Embedder.model_id` and `Embedder.dims`. |
| SPEC-05 R3 | `bootstrap.common.load_token_registry(path) -> dict[str, AuthContext]` and `TokenRegistryError` are added. `AuthContext.role` is `Role` (`team_lead` or `agent`). It is the single registry parser. PLAN-SPEC-05 withdrew the direct request and calls P04b's `bootstrap.api.load_registry`, so that loader must delegate to `load_token_registry` and only re-raise `TokenRegistryError` as `RegistryLoadError` (a subclass). No second parser (no `api.auth.parse_registry` or equivalent) may exist, so the strictness (extra fields, role enum) cannot drift. PLAN-SPEC-04 P04b-T3 and X-2 already state this. |
| SPEC-01 R3 (config import) / R2 (`.env` relative to cwd) | Asserted by `test_s00_ac6_config_import_is_light` and `test_s00_ac6_env_file_relative_to_cwd` (P00-T5). |
| SPEC-01 R12 / SPEC-05 R7 (`.gitignore`) | `.gitignore` already lists `data/` from S0 preflight; P00 does not edit it and asserts it in `test_s00_ac15_gitignore_covers_data` (P00-T13). |
| SPEC-04 R00-11 (no other tools) | Each structured-output runnable binds only its one FN (P00-T8 Action). The behavioural test is P04a's `test_s04_ac44_adapter_binds_only_structured_output_fn`. |
| SPEC-05 R4 / R5 / R6 / R7 | As requested. `hcs eval` argv is passed through unparsed, `pyarrow` is not ARCH-08-forbidden, the `eval` marker gets sockets, `HCS_TODAY=2026-06-01`, and `make e2e` ends with the gate. |

Name mapping for PLAN-SPEC-04 (requested name → PLAN-00 name):
- `Timeframe` → `DateRange(start, end)`
- `LexicalSpec(name_text, email, phone, geo_center, zip, city, limit)` →
  `LexicalQuery(name_text, email, phone, near: GeoCircle(lat, lng, radius_m), coarse: LocationFilter(field="zip"|"city", values), limit)`
- `VectorSpec(features_any=...)` → `VectorQuery(features=...)`. An empty tuple means no
  condition.
- `ChunkLink` → `ContactLink`
- `StoredChunk` → `ChunkView` (it adds `doc_id`)
- `ChunkHit` → `VectorHit`
- `ContactSummary` → `ContactRef`
- `SearchResultRef` → `SearchRecordResult`
- `ContactResult` → `SearchResult`
- `StoreError` is unchanged (`StoreUnavailable` is a subclass).

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | Which current small chat model supports function calling and `temperature` (A.2, "confirmed at P00")? The implementer has no network and cannot verify. | `HCS_CHAT_MODEL` default `gpt-4.1-mini`; `_supports_temperature` returns False for `o1`, `o3`, `o4` and `gpt-5*`. Confirm during the optional live run and record the result in ADR-007. | Only the optional live run. Hermetic tests use the fake. |
| 2 | `langchain-openai==1.8.0` hard-depends on `tiktoken`, which D11 and A.8 say "never add". | Accept it as transitive only. It is never declared or imported, and `check_embedding_ctx_length=False` is set. S00-AC-10 and S00-AC-13 assert it is not loaded, and ARCH-01/02 forbid it. | tiktoken sits in `uv.lock`. A reviewer could flag it, but nothing executes it. |
| 3 | The adapter imports `openai` (exception classes) as a transitive of `langchain-openai` and does not declare it. | Do not declare it. The import is lazy, inside `adapters/openai_models.py` only, and `uv.lock` pins the version. Alternative: declare `openai==3.51.0` explicitly. | Declaring it would go beyond the A.8 list. Not declaring it relies on the transitive. |
| 4 | Image pin form. | `mongodb/mongodb-atlas-local:8.0.38@sha256:7320595f…eddaa`. The locally pulled `8.0` is that digest, and the tag `8.0.38` matches on Docker Hub. The timestamped alias is `8.0.38-20261124T121746Z`. | The digest pin is the most exact. Upgrading is deliberate and re-runs S00-AC-5. |
| 5 | The mongot data path is not declared as a volume in the image. Only `/data/db` and `/data/configdb` are declared. | Persist only those two. After a restart, mongot rebuilds its indexes from mongod, so run `hcs indexes wait` again. | Slower restarts, but correct. |
| 6 | Where the [verify P00] outcomes go: `latestDefinition` shape, status transitions, `exact: true`, `count.total` exactness, `in: []`, create on a missing collection, the "already exists" error code (`test_s00_ac5_duplicate_index_error_code`), the `OperationFailure` codes retried while mongot starts (`test_s00_ac5_startup_retry_codes`), the `include_raw` shape. `docs/adr/` and `docs/INSIGHTS.md` are not P00 owned paths. | The capability test records them with `record_property`. The P00 implementer lists them in the handback. The main session writes them into ADR-008/ADR-007 and the `foundation` section of INSIGHTS before wave 1, since P03-T1, T2 and T7 read them. | Without this step, P03 works from skill defaults. |
| 7 | A.1 says "remaining text → `semantic_text`", which is ambiguous. | Remove only the relative-date phrase and the name fragment, and keep location and vocabulary words, which carry meaning for the hashing embedder. The rule is not tuned to the golden set. | Affects fake-provider eval numbers (P7: reported as fake quality). |
| 8 | Whether uv_build includes `src/contact_search/api/static/**` in the wheel (PLAN-SPEC-06 R0-2). This cannot be checked at P00, because the directory is empty. | Keep uv_build. After P06 lands, `uv build` plus a wheel listing check goes in PLAN-SPEC-06's DoD. If the files are missing, switch to hatchling as a PLAN-00 change. | Affects non-editable installs only. `uv sync` (editable) is unaffected. |
| 9 | `make e2e` needs a clean `hcs_fake`, because AC-12 compares the run-1 DLQ to the planted rows. BLUEPRINT does not say to reset it. | Drop only `hcs_fake` at the start of `e2e`. Never touch `hcs_openai`. | The e2e run is reproducible. Running e2e wipes local fake data. |
| 10 | Numbering. BLUEPRINT gives five P00 acceptance items. This plan adds S00-AC-6 to S00-AC-15 for the Step 3 contracts. | Keep them, so the verifier can check the contracts. | More tests in P00. No scope change. |
| 11 | Integration and eval sockets are limited to `127.0.0.1` and `::1` (security skill: "Integration tests may reach only localhost"). This conflicts with the ADR-008 fallback to an Atlas cloud cluster. | Localhost only. A cloud-fallback run is a PLAN-00 change request to `tests/conftest.py`. | Integration tests cannot run against a cloud URI as is. |
| 12 | The `HCS_DB` policy differs by marker. SPEC-03 R10 asks for `hcs_test_default` everywhere. SPEC-04 integration recipes read data that e2e ingested into `hcs_fake`. | Unmarked and `integration` tests get `HCS_DB=hcs_test_default`. Tests that read e2e data use the `e2e_db_name` fixture explicitly. `eval` tests keep the inherited `HCS_DB`. | PLAN-SPEC-04 (P04b) must use `e2e_db_name` or write its own fixtures through `atlas_db_name`. |
| 13 | The CLI exit code for a missing bootstrap module. | 1, with `not implemented yet (...)`. Unknown or no command gives 2. | `make e2e` before wave 3 fails fast with a clear message. |
| 14 | The vocabulary terms are chosen here. DESIGN gives only `pool`, `garage`, `waterfront`, …. | The 16 features and the word tables listed under "Shared contracts". P01 mirrors them (ARCH-07) and must keep person names disjoint from `ALL_TERMS`, including season words such as Summer, Winter, Spring and Fall. | Affects P01 name lists and SPEC-04 router exclusion. |

## Definition of done
- [ ] `uv sync --locked`
- [ ] `uv run ruff check src tests`
- [ ] `uv run ruff format --check src tests`
- [ ] `uv run lint-imports` (11 contracts kept; only "unmatched ignore" warnings for `ingestion.chunking` and `ingestion.extract`)
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q -m "not integration and not eval"`
- [ ] `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_atlas_capabilities.py -rA` (capability gate; on failure stop and revisit ADR-008)
- [ ] `uv run pytest --collect-only -q -k "s00_acK_"` lists at least one test for each K = 1..15
- [ ] `uv run hcs --help` exits 0; `uv run hcs synth --seed 1` prints `not implemented yet` and exits 1
- [ ] Greps print nothing:
  - `grep -rnE '(^|[^_.a-zA-Z])hash\(' src/contact_search`
  - `grep -rnE '^\s*(import|from)\s+(openai|langchain_openai)\b' tests/unit tests/fakes`
  - `grep -rn 'SecurityScope(' src/contact_search | grep -v 'class SecurityScope'`
- [ ] No file under `src/contact_search/api/static/`
- [ ] No file changed outside the owned paths (`git diff --name-only "$BASE_SHA"; git ls-files --others --exclude-standard`)
- [ ] The handback lists the [verify P00] observations (Open question 6), including the startup-retry `OperationFailure` codes and the duplicate-index error code for P03
