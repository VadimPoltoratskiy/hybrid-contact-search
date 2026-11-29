"""P05-T3: only the evaluation harness and synth name the golden file and the manifest (S05-AC-7).

The import-linter contracts (ARCH-01/03/04/05) forbid domain, ingestion, query, adapters and api
from importing ``contact_search.eval``; ``uv run lint-imports`` checks that, not this test.
"""

from pathlib import Path

import contact_search

SRC = Path(contact_search.__file__).resolve().parent
NAMES = ("golden_hand.jsonl", "manifest.json")
ALLOWED = ("eval", "synth")


def test_s05_ac7_no_golden_or_manifest_name_outside_eval_and_synth() -> None:
    offenders: list[str] = []
    files = sorted(SRC.rglob("*.py"))
    assert files
    for path in files:
        rel = path.relative_to(SRC)
        if rel.parts[0] in ALLOWED:
            continue
        text = path.read_text(encoding="utf-8")
        offenders += [f"{rel}: {name}" for name in NAMES if name in text]
    assert offenders == []


def test_s05_ac7_the_names_live_in_the_harness() -> None:
    text = (SRC / "eval" / "golden.py").read_text(encoding="utf-8")
    assert all(name in text for name in NAMES)
