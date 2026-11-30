"""Record the pre-``shared_place`` seed-42 reference data (PLAN-SPEC-01-shared-place P01b-T1).

Run once, on the generator as it was before Decision S01-Q14, from the repository root:

    uv run python tests/unit/synth/capture_baseline.py

It writes ``tests/unit/synth/baseline_seed42.json`` and refuses to overwrite an existing file, so
the reference can never be recaptured from a generator that already has the variant (P7).
``test_shared_place.py`` and ``seed42_check.py`` compare later output against it. Not collected
by pytest (no ``test_`` prefix).
"""

import hashlib
import json
import sys
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final

BASELINE: Final = Path(__file__).with_name("baseline_seed42.json")
SEED: Final = 42
TODAY: Final = date(2026, 6, 1)
QUERY_MAX_LEN: Final = 300
_LISTS_EXCLUDED: Final = ("planted_cases", "planted_digest")


def _iso(value: object) -> str:
    if isinstance(value, datetime | date):
        return value.isoformat()
    raise TypeError(f"not JSON serialisable: {type(value).__name__}")


def canonical(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode() if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def row_digest(columns: Mapping[str, object]) -> str:
    """First 16 hex characters of SHA-256 over the ordered ``[column, value]`` pairs."""
    pairs = [[k, v] for k, v in columns.items()]
    return sha256_hex(json.dumps(pairs, default=_iso, ensure_ascii=False))[:16]


def case_digest(case: Mapping[str, Any]) -> str:
    return sha256_hex(canonical(dict(case)))


def manifest_other(manifest: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical manifest without ``planted_cases`` and ``planted_digest``."""
    rest = {k: v for k, v in manifest.items() if k not in _LISTS_EXCLUDED}
    return sha256_hex(canonical(rest))


def snapshot(batch: int) -> dict[str, Any]:
    from contact_search.synth import render
    from contact_search.synth.generate import generate
    from contact_search.synth.model import Params

    ds = generate(Params(seed=SEED, today=TODAY, batch=batch, query_max_len=QUERY_MAX_LEN))
    artifacts = render.render(ds)
    manifest = render.manifest(ds)
    return {
        "artifacts": {name: sha256_hex(data) for name, data in sorted(artifacts.items())},
        "rows": {
            row.doc_id: row_digest(row.columns)
            for source in sorted(ds.rows)
            for row in ds.rows[source]
        },
        "planted_cases": {c.case_id: case_digest(c.to_dict()) for c in ds.planted_cases},
        "manifest_other": manifest_other(manifest),
        "row_counts": manifest["row_counts"],
        "planted_digest": manifest["planted_digest"],
    }


def main() -> int:
    if BASELINE.exists():
        sys.stderr.write(f"refusing to overwrite {BASELINE.name}\n")
        return 0
    data = {
        "seed": SEED,
        "today": TODAY.isoformat(),
        "query_max_len": QUERY_MAX_LEN,
        "batches": {str(b): snapshot(b) for b in (1, 2)},
    }
    BASELINE.write_text(json.dumps(data, sort_keys=True, indent=1, ensure_ascii=False) + "\n")
    sys.stdout.write(f"wrote {BASELINE.name}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
