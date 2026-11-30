"""The golden set: the frozen hand file plus rows derived from the manifest planted cases.

Only the evaluation harness (and synth) read the hand file and the manifest (S05-AC-7). Defects
and mismatches carry ids, field names and fixed reason codes, never the query text (S05-AC-21).
"""

import hashlib
import json
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final, NamedTuple

from contact_search.domain.metrics import METRICS_VERSION, MIN_ROWS_PER_CLASS, QUALITY_CLASSES
from contact_search.eval.ground_truth import GroundTruth

GOLDEN_HAND_FILE: Final = "golden_hand.jsonl"
MANIFEST_FILE: Final = "manifest.json"

GOLDEN_CLASSES: Final[tuple[str, ...]] = (*QUALITY_CLASSES, "adversarial")
_META_KEYS: Final = frozenset({"kind", "seed", "today", "planted_sha256", "metrics_version"})
_QUERY_REQUIRED: Final = frozenset({"kind", "query_id", "tenant_id", "class", "query"})
_QUERY_OPTIONAL: Final = frozenset({"relevant_contact_ids", "base_query"})
_SHA256_RE: Final = re.compile(r"^[0-9a-f]{64}$")
_FINGERPRINT_KEYS: Final[tuple[str, ...]] = (
    "query_id",
    "tenant_id",
    "class",
    "query",
    "relevant_contact_ids",
    "base_query",
    "new_lead_doc_ids",
)

# Per-variant slices of class ``descriptive`` (S05-AC-29, S05-Q14). Informational only: the
# slice label is not a golden-row field, so ``_FINGERPRINT_KEYS`` and the fingerprint are unchanged.
SLICE_CLASS: Final = "descriptive"
SHARED_PLACE_VARIANT: Final = "shared_place"
SHARED_PLACE_SLICE: Final = "descriptive/shared_place"
OTHER_SLICE: Final = "descriptive/other"
SLICES: Final[tuple[str, ...]] = (SHARED_PLACE_SLICE, OTHER_SLICE)


def default_golden_path() -> Path:
    """``<repo>/eval/golden_hand.jsonl`` (src layout), independent of the working directory."""
    return Path(__file__).resolve().parents[3] / "eval" / GOLDEN_HAND_FILE


@dataclass(frozen=True)
class GoldenMeta:
    seed: int
    today: date
    planted_sha256: str
    metrics_version: str


@dataclass(frozen=True)
class GoldenRow:
    query_id: str
    origin: str  # "hand" | "planted"
    tenant_id: str
    cls: str
    query: str
    relevant_contact_ids: tuple[str, ...]
    base_query: str | None = None
    new_lead_doc_ids: tuple[str, ...] = ()

    @property
    def ranked(self) -> bool:
        return self.cls in QUALITY_CLASSES and bool(self.relevant_contact_ids)


@dataclass(frozen=True)
class Defect:
    where: str  # a query_id, "line <n>" or "file"
    field: str
    reason: str


@dataclass(frozen=True)
class Mismatch:
    item: str
    golden: str
    actual: str


class ClassCount(NamedTuple):
    cls: str
    n: int


class ManifestMissing(Exception):
    """``<data_dir>/manifest.json`` is missing or not a JSON object. Names no content."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"{MANIFEST_FILE} {reason}")


def load_manifest(data_dir: Path) -> dict[str, Any]:
    path = data_dir / MANIFEST_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ManifestMissing("missing") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ManifestMissing("malformed") from None
    if not isinstance(data, dict):
        raise ManifestMissing("malformed")
    return data


# ---------------------------------------------------------------- hand file


def _is_iso_date(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _meta_defects(obj: Mapping[str, Any], where: str) -> list[Defect]:
    defects = [Defect(where, str(k), "unknown_key") for k in sorted(set(obj) - _META_KEYS)]
    defects += [Defect(where, k, "missing") for k in sorted(_META_KEYS - set(obj))]
    seed = obj.get("seed")
    if "seed" in obj and (isinstance(seed, bool) or not isinstance(seed, int)):
        defects.append(Defect(where, "seed", "not_int"))
    if "today" in obj and not _is_iso_date(obj["today"]):
        defects.append(Defect(where, "today", "not_iso_date"))
    sha = obj.get("planted_sha256")
    if "planted_sha256" in obj and not (isinstance(sha, str) and _SHA256_RE.match(sha)):
        defects.append(Defect(where, "planted_sha256", "not_sha256"))
    if "metrics_version" in obj and not isinstance(obj.get("metrics_version"), str):
        defects.append(Defect(where, "metrics_version", "not_str"))
    return defects


def _str_list(value: object) -> list[str] | None:
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        return None
    return list(value)


def _query_row(
    obj: Mapping[str, Any], line_no: int, query_max_len: int
) -> tuple[GoldenRow | None, list[Defect]]:
    raw_id = obj.get("query_id")
    where = raw_id if isinstance(raw_id, str) and raw_id else f"line {line_no}"
    defects = [
        Defect(where, str(k), "unknown_key")
        for k in sorted(set(obj) - _QUERY_REQUIRED - _QUERY_OPTIONAL)
    ]
    defects += [Defect(where, k, "missing") for k in sorted(_QUERY_REQUIRED - set(obj))]
    if isinstance(raw_id, str) and raw_id and not raw_id.startswith("H-"):
        defects.append(Defect(where, "query_id", "bad_prefix"))
    elif "query_id" in obj and not (isinstance(raw_id, str) and raw_id):
        defects.append(Defect(where, "query_id", "not_str"))
    tenant = obj.get("tenant_id")
    if "tenant_id" in obj and not (isinstance(tenant, str) and tenant):
        defects.append(Defect(where, "tenant_id", "not_str"))
    cls = obj.get("class")
    if "class" in obj and cls not in GOLDEN_CLASSES:
        defects.append(Defect(where, "class", "unknown_class"))
    query = obj.get("query")
    if "query" in obj:
        if not isinstance(query, str) or not query.strip():
            defects.append(Defect(where, "query", "empty"))
        elif len(query) > query_max_len:
            defects.append(Defect(where, "query", "too_long"))
    relevant: list[str] = []
    if "relevant_contact_ids" in obj:
        parsed = _str_list(obj["relevant_contact_ids"])
        if parsed is None:
            defects.append(Defect(where, "relevant_contact_ids", "not_str_list"))
        else:
            relevant = parsed
    if cls in QUALITY_CLASSES and not relevant and "relevant_contact_ids" not in obj:
        defects.append(Defect(where, "relevant_contact_ids", "missing"))
    elif cls in QUALITY_CLASSES and not relevant:
        defects.append(Defect(where, "relevant_contact_ids", "empty"))
    base = obj.get("base_query")
    if "base_query" in obj:
        if cls != "adversarial":
            defects.append(Defect(where, "base_query", "not_adversarial"))
        elif not isinstance(base, str) or not base.strip():
            defects.append(Defect(where, "base_query", "empty"))
        elif len(base) > query_max_len:
            defects.append(Defect(where, "base_query", "too_long"))
    if defects:
        return None, defects
    row = GoldenRow(
        query_id=str(raw_id),
        origin="hand",
        tenant_id=str(tenant),
        cls=str(cls),
        query=str(query),
        relevant_contact_ids=tuple(sorted(set(relevant))),
        base_query=base if isinstance(base, str) else None,
    )
    return row, []


def _meta(obj: Mapping[str, Any]) -> GoldenMeta:
    return GoldenMeta(
        seed=int(obj["seed"]),
        today=date.fromisoformat(str(obj["today"])),
        planted_sha256=str(obj["planted_sha256"]),
        metrics_version=str(obj["metrics_version"]),
    )


def load_hand(
    path: Path, *, query_max_len: int
) -> tuple[GoldenMeta | None, list[GoldenRow], list[Defect]]:
    """Parse and check the hand file against the golden-row contract (S05-AC-2)."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None, [], [Defect("file", "golden_hand", "missing")]
    except OSError:
        return None, [], [Defect("file", "golden_hand", "unreadable")]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, [], [Defect("file", "golden_hand", "not_utf8")]

    meta: GoldenMeta | None = None
    rows: list[GoldenRow] = []
    defects: list[Defect] = []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        return None, [], [Defect("file", "golden_hand", "empty")]
    meta_seen = False
    for line_no, line in enumerate(lines, start=1):
        where = f"line {line_no}"
        if not line.strip():
            defects.append(Defect(where, "line", "blank"))
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            defects.append(Defect(where, "line", "malformed_json"))
            continue
        if not isinstance(obj, dict):
            defects.append(Defect(where, "line", "not_object"))
            continue
        kind = obj.get("kind")
        if kind == "meta":
            if meta_seen:
                defects.append(Defect(where, "kind", "meta_duplicate"))
                continue
            meta_seen = True
            if line_no != 1:
                defects.append(Defect(where, "kind", "meta_not_first"))
            found = _meta_defects(obj, where)
            defects += found
            if not found and line_no == 1:
                meta = _meta(obj)
            continue
        if line_no == 1:
            defects.append(Defect(where, "kind", "meta_missing"))
        if kind != "query":
            defects.append(Defect(where, "kind", "unknown_kind"))
            continue
        row, found = _query_row(obj, line_no, query_max_len)
        defects += found
        if row is not None:
            rows.append(row)
    return meta, rows, defects


# ---------------------------------------------------------------- planted rows


def derive_planted(manifest: Mapping[str, Any]) -> list[GoldenRow]:
    """One golden row per manifest planted case (SPEC-05 "Planted rows derived ...")."""
    cases: Sequence[Mapping[str, Any]] = manifest["planted_cases"]
    by_id = {str(c["case_id"]): c for c in cases}
    rows: list[GoldenRow] = []
    for case in cases:
        kind = str(case["kind"])
        cls = str(case["query_class"])
        base_query: str | None = None
        if kind == "injection_query":
            cls = "adversarial"
            base_query = str(by_id[str(case["base_case_id"])]["query"])
        new_leads: tuple[str, ...] = ()
        if kind == "possible_new_lead":
            new_leads = tuple(sorted({str(d) for d in case["expected_doc_ids"]}))
        rows.append(
            GoldenRow(
                query_id=f"P-{case['case_id']}",
                origin="planted",
                tenant_id=str(case["tenant_id"]),
                cls=cls,
                query=str(case["query"]),
                relevant_contact_ids=tuple(sorted({str(c) for c in case["expected_contact_ids"]})),
                base_query=base_query,
                new_lead_doc_ids=new_leads,
            )
        )
    return sorted(rows, key=lambda r: r.query_id)


def planted_fingerprint(rows: Iterable[GoldenRow]) -> str:
    """SHA-256 of the canonical JSON of the planted rows (frozen key set, sorted rows)."""
    payload = [
        dict(
            zip(
                _FINGERPRINT_KEYS,
                (
                    r.query_id,
                    r.tenant_id,
                    r.cls,
                    r.query,
                    list(r.relevant_contact_ids),
                    r.base_query,
                    list(r.new_lead_doc_ids),
                ),
                strict=True,
            )
        )
        for r in sorted(rows, key=lambda r: r.query_id)
    ]
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def slice_labels(manifest: Mapping[str, Any], rows: Sequence[GoldenRow]) -> dict[str, str]:
    """``query_id`` -> slice label for every ``descriptive`` row (S05-AC-29).

    A planted row whose manifest case has the optional ``variant == "shared_place"`` is
    ``descriptive/shared_place``; every other ``descriptive`` row, hand rows included, is
    ``descriptive/other``. Rows of other classes get no label.
    """
    cases = manifest.get("planted_cases")
    shared: set[str] = set()
    if isinstance(cases, Sequence):
        shared = {
            f"P-{case.get('case_id')}"
            for case in cases
            if isinstance(case, Mapping) and case.get("variant") == SHARED_PLACE_VARIANT
        }
    return {
        row.query_id: (
            SHARED_PLACE_SLICE
            if row.origin == "planted" and row.query_id in shared
            else OTHER_SLICE
        )
        for row in rows
        if row.cls == SLICE_CLASS
    }


# ---------------------------------------------------------------- checks


def validate_rows(
    rows: Sequence[GoldenRow], gt: GroundTruth, team_lead_tenants: Collection[str]
) -> list[Defect]:
    """Unique ids, known tenants with a team lead, relevant ids owned by the row's tenant."""
    defects: list[Defect] = []
    counts = Counter(r.query_id for r in rows)
    defects += [Defect(qid, "query_id", "duplicate") for qid in sorted(counts) if counts[qid] > 1]
    tenants = gt.tenants()
    for row in rows:
        if row.tenant_id not in tenants:
            defects.append(Defect(row.query_id, "tenant_id", "unknown_tenant"))
            continue
        if row.tenant_id not in team_lead_tenants:
            defects.append(Defect(row.query_id, "tenant_id", "no_team_lead"))
        for contact_id in row.relevant_contact_ids:
            owner = gt.contact_tenant(contact_id)
            if owner is None:
                defects.append(Defect(row.query_id, "relevant_contact_ids", "unknown_contact"))
            elif owner != row.tenant_id:
                defects.append(Defect(row.query_id, "relevant_contact_ids", "other_tenant"))
    return defects


def check_freeze(
    meta: GoldenMeta, *, manifest_seed: int, evaluation_date: date, planted_sha256: str
) -> list[Mismatch]:
    """The four frozen items of the meta row (S05-AC-3)."""
    pairs = [
        ("seed", str(meta.seed), str(manifest_seed)),
        ("today", meta.today.isoformat(), evaluation_date.isoformat()),
        ("planted_sha256", meta.planted_sha256, planted_sha256),
        ("metrics_version", meta.metrics_version, METRICS_VERSION),
    ]
    return [Mismatch(item, golden, actual) for item, golden, actual in pairs if golden != actual]


def check_min_rows(rows: Iterable[GoldenRow]) -> list[ClassCount]:
    """Quality classes with fewer ranked rows than ``MIN_ROWS_PER_CLASS`` (S05-AC-4)."""
    counts = Counter(r.cls for r in rows if r.ranked)
    return [
        ClassCount(cls, counts.get(cls, 0))
        for cls in QUALITY_CLASSES
        if counts.get(cls, 0) < MIN_ROWS_PER_CLASS
    ]


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
