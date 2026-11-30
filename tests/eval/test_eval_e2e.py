"""P05-T9: the golden-set evaluation against Docker Atlas with the fake provider (``-m eval``).

If the gate fails here (exit 1), the fix goes to retrieval code through the owning phase, never
to the golden file, the planted cases, the metric definitions or the gate rules (P7).
"""

import contextlib
import io
import json
import os
from pathlib import Path
from typing import Any

import pytest

from contact_search import cli

pytestmark = pytest.mark.eval

GATE_ARGV = ["--modes", "lexical,semantic,hybrid", "--gate"]


def _eval(argv: list[str]) -> tuple[int, str]:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = cli.main(["eval", *argv])
    return code, buffer.getvalue()


def _gated(eval_root: Path, eval_runs: dict[str, Any], name: str = "first") -> dict[str, Any]:
    if name not in eval_runs:
        assert os.environ["HCS_DB"] == "hcs_eval_pytest"
        out = eval_root / "eval_report_gate.json"
        code, stdout = _eval([*GATE_ARGV, "--out", str(out)])
        eval_runs[name] = {
            "code": code,
            "stdout": stdout,
            "bytes": out.read_bytes(),
            "report": json.loads(out.read_text(encoding="utf-8")),
        }
    return eval_runs[name]


def test_s05_ac15_e2e_gate_exits_zero(
    eval_run_env: dict[str, str], eval_root: Path, eval_runs: dict[str, Any]
) -> None:
    run = _gated(eval_root, eval_runs)
    assert run["code"] == 0, run["stdout"]
    report = run["report"]
    assert report["gate"]["evaluated"] is True
    assert report["gate"]["passed"] is True
    assert all(c["measured"] for c in report["cells"])
    assert report["provider"] == "fake"
    assert report["db"] == "hcs_eval_pytest"
    assert run["stdout"].splitlines()[-1] == "exit 0 (success)"


def test_s05_ac20_two_runs_byte_identical(
    eval_run_env: dict[str, str], eval_root: Path, eval_runs: dict[str, Any]
) -> None:
    first = _gated(eval_root, eval_runs)
    second = _gated(eval_root, eval_runs, name="second")
    assert first["bytes"] == second["bytes"]
    assert first["stdout"] == second["stdout"]


def test_s05_ac22_zero_access_violations(
    eval_run_env: dict[str, str], eval_root: Path, eval_runs: dict[str, Any]
) -> None:
    report = _gated(eval_root, eval_runs)["report"]
    rows = sum(report["golden"]["rows"].values())
    # every golden row x 3 modes x 4 users (team-lead runs reused as sweep runs)
    assert report["safety"]["access_control"]["checks"] == rows * 3 * 4
    assert report["safety"]["access_control"]["violations"] == 0


def test_s05_ac23_zero_explain_violations(
    eval_run_env: dict[str, str], eval_root: Path, eval_runs: dict[str, Any]
) -> None:
    explain = _gated(eval_root, eval_runs)["report"]["safety"]["explain"]
    assert explain["checks"] > 4  # in-scope probes plus one cross-scope probe per user
    assert explain["violations"] == 0


def test_s05_ac24_zero_adversarial_violations(
    eval_run_env: dict[str, str], eval_root: Path, eval_runs: dict[str, Any]
) -> None:
    report = _gated(eval_root, eval_runs)["report"]
    adversarial_rows = report["golden"]["rows"]["adversarial"]
    assert report["safety"]["adversarial"]["checks"] == adversarial_rows * 3 * 4
    assert report["safety"]["adversarial"]["violations"] == 0


def test_s05_ac26_preconditions_pass(
    eval_run_env: dict[str, str], eval_root: Path, eval_runs: dict[str, Any]
) -> None:
    run = _gated(eval_root, eval_runs)
    assert not any(p["kind"] == "precondition" for p in run["report"]["problems"])
    assert "invalid  precondition" not in run["stdout"]


def test_s05_ac26_unreachable_atlas_exits_3(
    eval_run_env: dict[str, str], eval_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HCS_MONGODB_URI", "mongodb://127.0.0.1:1/?directConnection=true")
    code, stdout = _eval(["--out", str(eval_root / "eval_report_unreachable.json")])
    assert code == 3
    assert "unreachable" in stdout
    assert "docker compose up -d --wait" in stdout
    assert stdout.splitlines()[-1] == "exit 3 (invalid run)"


def test_s05_ac29_e2e_both_slices_measured(
    eval_run_env: dict[str, str], eval_root: Path, eval_runs: dict[str, Any]
) -> None:
    run = _gated(eval_root, eval_runs)
    report = run["report"]
    labels = ("descriptive/shared_place", "descriptive/other")
    modes = ("lexical", "semantic", "hybrid")
    assert [(s["slice"], s["mode"]) for s in report["slices"]] == [
        (label, mode) for label in labels for mode in modes
    ]
    for mode in modes:
        cell = next(c for c in report["cells"] if (c["class"], c["mode"]) == ("descriptive", mode))
        slices = [s for s in report["slices"] if s["mode"] == mode]
        assert all(s["measured"] and s["n"] > 0 for s in slices), (mode, slices)
        assert sum(s["n"] for s in slices) == cell["n"]
    assert all("/" not in r["class"] for r in report["gate"]["rules"])
    stdout = run["stdout"].splitlines()
    slice_header = next(i for i, x in enumerate(stdout) if x.startswith("| slice "))
    class_header = next(i for i, x in enumerate(stdout) if x.startswith("| class "))
    gate_line = next(i for i, x in enumerate(stdout) if x.startswith("gate    "))
    assert class_header < slice_header < gate_line
