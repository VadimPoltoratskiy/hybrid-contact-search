"""Check a seed-42 ``hcs synth`` artifact set against the pre-variant reference (P01b-T6).

    uv run python tests/unit/synth/seed42_check.py <HCS_DATA_DIR>

It reads ``manifest.json``, the six tables and the contacts, gazetteer and users files from the
directory and checks, against ``baseline_seed42.json`` for the manifest's batch: 78 planted cases
(39 per tenant, 6 ``shared_place`` per tenant), every reference case id present with an unchanged
canonical digest, equal ``row_counts``, ``manifest_other`` digest, table key sets and contacts,
gazetteer and users files, and a ``planted_digest`` that differs from the reference. It prints
``planted_cases=``, ``planted_digest=`` and the SPEC-05 planted fingerprint (computed with its own
copy of the SPEC-05 canonical-JSON rule, no ``contact_search.eval`` import) for the S05-Q15
decision. Exit 0 on success, 1 naming the first failing item. Not collected by pytest.
"""

import hashlib
import json
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

import pyarrow.parquet as pq

if __package__ in (None, ""):  # run as a script: make ``tests.unit.synth`` importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tests.unit.synth import capture_baseline

TOTAL_CASES: Final = 78
PER_TENANT: Final = 39
SHARED_PER_TENANT: Final = 6
KEY_COLUMN: Final[dict[str, str]] = {
    "showing_notes": "note_id",
    "call_summaries": "call_id",
    "email_log": "email_id",
    "open_house_signins": "signin_id",
    "listing_descriptions": "listing_id",
    "crm_activity": "event_id",
}
# SPEC-05 Contracts "Planted rows derived from the manifest": the frozen golden-row key set.
_FINGERPRINT_KEYS: Final[tuple[str, ...]] = (
    "query_id",
    "tenant_id",
    "class",
    "query",
    "relevant_contact_ids",
    "base_query",
    "new_lead_doc_ids",
)


def planted_fingerprint(cases: Sequence[Mapping[str, Any]]) -> str:
    """SHA-256 of the derived planted golden rows as canonical JSON (SPEC-05)."""
    by_id = {str(c["case_id"]): c for c in cases}
    rows = []
    for case in cases:
        kind = str(case["kind"])
        cls = "adversarial" if kind == "injection_query" else str(case["query_class"])
        base = str(by_id[str(case["base_case_id"])]["query"]) if kind == "injection_query" else None
        leads = (
            sorted({str(d) for d in case["expected_doc_ids"]})
            if kind == "possible_new_lead"
            else []
        )
        values = (
            f"P-{case['case_id']}",
            str(case["tenant_id"]),
            cls,
            str(case["query"]),
            sorted({str(c) for c in case["expected_contact_ids"]}),
            base,
            leads,
        )
        rows.append(dict(zip(_FINGERPRINT_KEYS, values, strict=True)))
    rows.sort(key=lambda r: str(r["query_id"]))
    text = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _problems(data_dir: Path, ref_all: Mapping[str, Any]) -> list[str]:
    manifest: dict[str, Any] = json.loads((data_dir / "manifest.json").read_text())
    ref = ref_all["batches"].get(str(manifest.get("batch")))
    if ref is None:
        return [f"no reference for batch {manifest.get('batch')}"]
    out: list[str] = []
    cases: list[dict[str, Any]] = manifest["planted_cases"]
    if len(cases) != TOTAL_CASES:
        out.append(f"planted_cases {len(cases)} != {TOTAL_CASES}")
    per_tenant = Counter(str(c["tenant_id"]) for c in cases)
    shared = Counter(str(c["tenant_id"]) for c in cases if c.get("variant") == "shared_place")
    for tenant in sorted(per_tenant):
        if per_tenant[tenant] != PER_TENANT:
            out.append(f"{tenant} planted_cases {per_tenant[tenant]} != {PER_TENANT}")
        if shared[tenant] != SHARED_PER_TENANT:
            out.append(f"{tenant} shared_place cases {shared[tenant]} != {SHARED_PER_TENANT}")
    digests = {str(c["case_id"]): capture_baseline.case_digest(c) for c in cases}
    for case_id, digest in sorted(ref["planted_cases"].items()):
        if digests.get(case_id) != digest:
            out.append(f"reference case {case_id} missing or changed")
    if manifest["row_counts"] != ref["row_counts"]:
        out.append("row_counts differ")
    if capture_baseline.manifest_other(manifest) != ref["manifest_other"]:
        out.append("manifest entries other than planted_cases differ")
    if manifest["planted_digest"] == ref["planted_digest"]:
        out.append("planted_digest equals the reference")
    for name in ("contacts.jsonl", "gazetteer.json", "users.json"):
        if capture_baseline.sha256_hex((data_dir / name).read_bytes()) != ref["artifacts"][name]:
            out.append(f"{name} differs")
    ref_ids = set(ref["rows"])
    for source, key in KEY_COLUMN.items():
        table = pq.read_table(data_dir / "warehouse" / f"{source}.parquet", columns=[key])
        ids = {f"{source}:{k}" for k in table.column(key).to_pylist()}
        if ids != {d for d in ref_ids if d.split(":", 1)[0] == source}:
            out.append(f"{source} key set differs")
    return out


def main(data_dir: str) -> int:
    root = Path(data_dir)
    ref_all: dict[str, Any] = json.loads(capture_baseline.BASELINE.read_text())
    manifest: dict[str, Any] = json.loads((root / "manifest.json").read_text())
    cases = manifest["planted_cases"]
    sys.stdout.write(
        f"planted_cases={len(cases)} planted_digest={manifest['planted_digest']} "
        f"planted_fingerprint={planted_fingerprint(cases)}\n"
    )
    problems = _problems(root, ref_all)
    for p in problems:
        sys.stdout.write(f"FAIL {p}\n")
    if problems:
        return 1
    sys.stdout.write("seed42_check ok\n")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.stderr.write("usage: seed42_check.py <HCS_DATA_DIR>\n")
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1]))
