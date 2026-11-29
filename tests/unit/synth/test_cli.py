"""P01-T8: ``hcs synth`` entry point and CLI behaviour (S01-AC-1, 8, 25, 30, 31).

Hermetic setup (TEST-01): the autouse fixture moves the cwd to a fresh ``tmp_path``, so the
relative ``.env`` that ``main`` passes to ``Settings`` never resolves to a developer's file.
Subprocesses get ``cwd`` set to a fresh tmp dir and an explicit ``env``. No test writes a
``.env`` file or reads the repo root's.
"""

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from contact_search import cli
from contact_search.bootstrap import synth as boot
from contact_search.synth import generate as gen
from contact_search.synth.model import SOURCES, Dataset

ARTIFACTS = (
    *(f"warehouse/{s}.parquet" for s in SOURCES),
    "contacts.jsonl",
    "gazetteer.json",
    "users.json",
    "manifest.json",
)
_RUN_MAIN = (
    "import sys; from contact_search.bootstrap.synth import main; sys.exit(main(sys.argv[1:]))"
)


@pytest.fixture(autouse=True)
def _isolated_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)


def _hashes(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _tokens(data_dir: Path) -> list[str]:
    return list(json.loads((data_dir / "users.json").read_text()))


def _env(data_dir: Path, hashseed: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HCS_")}
    env.update(
        {
            "HCS_DATA_DIR": str(data_dir),
            "HCS_TODAY": "2026-06-01",
            "HCS_MODEL_PROVIDER": "fake",
            "PYTHONHASHSEED": hashseed,
        }
    )
    env.pop("OPENAI_API_KEY", None)
    return env


def _subprocess(tmp: Path, name: str, args: list[str], hashseed: str, code: str = _RUN_MAIN):
    work = tmp / f"{name}-cwd"
    work.mkdir()
    data_dir = tmp / f"{name}-data"
    proc = subprocess.run(
        [sys.executable, "-c", code, *args],
        cwd=work,
        env=_env(data_dir, hashseed),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    return proc, data_dir


# ---------------------------------------------------------------- S01-AC-1


def test_s01_ac1_cli_writes_artifact_set_and_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "missing" / "data"
    monkeypatch.setenv("HCS_DATA_DIR", str(data_dir))
    monkeypatch.setenv("HCS_TODAY", "2026-06-01")

    assert cli.main(["synth", "--seed", "42"]) == 0

    out = capsys.readouterr().out.splitlines()
    assert data_dir.is_dir()
    for name in ARTIFACTS:
        assert (data_dir / name).is_file(), name
    assert out[0] == f"synth seed=42 today=2026-06-01 batch=1 data_dir={data_dir}"
    assert out[1] == "tenants=2 agents=8 contacts=300 users=4"
    source_lines = [line for line in out if line.startswith("source=")]
    assert len(source_lines) == 6
    for line in source_lines:
        fields = dict(part.split("=", 1) for part in line.split())
        assert set(fields) == {"source", "rows", "corrupt", "injection"}
        table = pq.read_table(data_dir / "warehouse" / f"{fields['source']}.parquet")
        assert int(fields["rows"]) == table.num_rows
    manifest = json.loads((data_dir / "manifest.json").read_text())
    assert out[-1] == (
        f"planted_cases={len(manifest['planted_cases'])} "
        f"planted_digest={manifest['planted_digest']}"
    )
    assert len(out) == 9


def test_s01_ac1_today_unset_uses_utc_date(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("HCS_DATA_DIR", str(data_dir))
    monkeypatch.delenv("HCS_TODAY", raising=False)
    before = datetime.now(UTC).date()

    assert boot.main(["--seed", "42"]) == 0

    after = datetime.now(UTC).date()
    today = json.loads((data_dir / "manifest.json").read_text())["today"]
    assert today in {before.isoformat(), after.isoformat()}


# ---------------------------------------------------------------- S01-AC-8


@pytest.mark.parametrize("capture", ["capsys", "capfd"])
def test_s01_ac8_tokens_never_printed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    capture: str,
) -> None:
    cap: pytest.CaptureFixture[str] = request.getfixturevalue(capture)
    data_dir = tmp_path / "data"
    monkeypatch.setenv("HCS_DATA_DIR", str(data_dir))

    assert cli.main(["synth", "--seed", "42", "--batch", "2"]) == 0
    tokens = _tokens(data_dir)
    assert len(tokens) == 4

    original = gen.generate_batch1

    def broken(p: object) -> Dataset:
        ds = original(p)  # type: ignore[arg-type]
        return replace(ds, users=(*ds.users[:-1], replace(ds.users[-1], role="admin")))

    monkeypatch.setattr(gen, "generate_batch1", broken)
    assert cli.main(["synth", "--seed", "42"]) == 1

    captured = cap.readouterr()
    assert "source=showing_notes" in captured.out
    for text in (captured.out, captured.err):
        for token in tokens:
            assert token not in text
    assert "S01-AC-8" in captured.err


# ---------------------------------------------------------------- S01-AC-25


def test_s01_ac25_byte_identical_across_processes(tmp_path: Path) -> None:
    first, dir_1 = _subprocess(tmp_path, "h1", ["--seed", "42"], "1")
    second, dir_2 = _subprocess(tmp_path, "h2", ["--seed", "42"], "2")
    other, dir_3 = _subprocess(tmp_path, "s43", ["--seed", "43"], "1")
    for proc in (first, second, other):
        assert proc.returncode == 0, proc.stderr

    h1, h2, h3 = _hashes(dir_1), _hashes(dir_2), _hashes(dir_3)
    assert set(h1) == set(ARTIFACTS)
    assert h1 == h2
    assert any(h1[name] != h3[name] for name in ARTIFACTS)


# ---------------------------------------------------------------- S01-AC-30


def test_s01_ac30_cli_invalid_today_exits_1_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("HCS_DATA_DIR", str(data_dir))
    assert boot.main(["--seed", "42"]) == 0
    before = _hashes(data_dir)
    capsys.readouterr()

    monkeypatch.setenv("HCS_TODAY", "2026-02-30")
    assert cli.main(["synth", "--seed", "42"]) == 1

    err = capsys.readouterr().err
    assert "HCS_TODAY" in err
    assert len(err.strip().splitlines()) == 1
    assert _hashes(data_dir) == before


def test_s01_ac30_cli_unwritable_data_dir_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x\n")
    monkeypatch.setenv("HCS_DATA_DIR", str(blocker))

    assert cli.main(["synth", "--seed", "42"]) == 1

    err = capsys.readouterr().err
    assert str(blocker) in err
    assert len(err.strip().splitlines()) == 1
    assert blocker.read_text() == "x\n"


@pytest.mark.parametrize(
    "args",
    [[], ["--seed", "-1"], ["--seed", "x"], ["--seed", "42", "--batch", "3"]],
    ids=["no-seed", "negative-seed", "text-seed", "batch-3"],
)
def test_s01_ac30_cli_usage_errors_exit_2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("HCS_DATA_DIR", str(data_dir))
    assert cli.main(["synth", *args]) == 2
    assert capsys.readouterr().out == ""
    assert not data_dir.exists()


def test_s01_ac30_cli_invariant_violation_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("HCS_DATA_DIR", str(data_dir))
    assert cli.main(["synth", "--seed", "42"]) == 0
    before = _hashes(data_dir)
    tokens = _tokens(data_dir)
    capsys.readouterr()

    original = gen.generate_batch1

    def broken(p: object) -> Dataset:
        ds = original(p)  # type: ignore[arg-type]
        first = ds.contacts[0]
        return replace(ds, contacts=(replace(first, agent_ids=()), *ds.contacts[1:]))

    monkeypatch.setattr(gen, "generate_batch1", broken)
    assert cli.main(["synth", "--seed", "42"]) == 1

    captured = capsys.readouterr()
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1
    assert "S01-AC-2" in lines[0]
    for token in tokens:
        assert token not in captured.err
        assert token not in captured.out
    assert _hashes(data_dir) == before


# ---------------------------------------------------------------- S01-AC-31


def test_s01_ac31_subprocess_imports_no_db_or_model(tmp_path: Path) -> None:
    code = (
        "import sys\n"
        "from contact_search.bootstrap.synth import main\n"
        "rc = main(sys.argv[1:])\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] in "
        "{'pymongo', 'bson', 'openai', 'langchain_openai', 'langchain_core'}))\n"
        "sys.exit(rc)\n"
    )
    proc, data_dir = _subprocess(tmp_path, "imports", ["--seed", "42"], "0", code=code)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[-1] == "[]"
    assert set(_hashes(data_dir)) == set(ARTIFACTS)
