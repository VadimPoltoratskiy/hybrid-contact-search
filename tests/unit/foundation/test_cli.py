"""S00-AC-7: lazy CLI dispatch, argv rule and the not-implemented message."""

import subprocess
import sys
import types
from pathlib import Path

import pytest

from contact_search import cli

REPO_ROOT = Path(__file__).resolve().parents[3]
COMMANDS = ("synth", "indexes", "seed", "ingest", "serve", "eval")


def _inject(monkeypatch: pytest.MonkeyPatch, name: str, ret: int = 0) -> list[list[str]]:
    calls: list[list[str]] = []
    module = types.ModuleType(name)

    def main(argv: list[str]) -> int:
        calls.append(list(argv))
        return ret

    vars(module)["main"] = main
    monkeypatch.setitem(sys.modules, name, module)
    return calls


def test_s00_ac7_dispatch_table() -> None:
    assert cli.DISPATCH == {
        "synth": "contact_search.bootstrap.synth",
        "indexes": "contact_search.bootstrap.indexes",
        "seed": "contact_search.bootstrap.indexes",
        "ingest": "contact_search.bootstrap.ingest",
        "serve": "contact_search.bootstrap.api",
        "eval": "contact_search.bootstrap.eval",
    }


def test_s00_ac7_args_after_command_and_return_value(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _inject(monkeypatch, "contact_search.bootstrap.synth", ret=7)
    assert cli.main(["synth", "--seed", "42"]) == 7
    assert calls == [["--seed", "42"]]


def test_s00_ac7_indexes_gets_command_word(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _inject(monkeypatch, "contact_search.bootstrap.indexes")
    assert cli.main(["seed", "contacts"]) == 0
    assert cli.main(["indexes", "apply", "--wait"]) == 0
    assert cli.main(["indexes", "wait"]) == 0
    assert calls == [["seed", "contacts"], ["indexes", "apply", "--wait"], ["indexes", "wait"]]


@pytest.mark.parametrize("command", COMMANDS)
def test_s00_ac7_missing_module_not_implemented(
    command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = cli.DISPATCH[command]
    monkeypatch.delitem(sys.modules, target, raising=False)
    real_import = cli.importlib.import_module

    def fake_import(name: str) -> types.ModuleType:
        if name == target:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return real_import(name)

    monkeypatch.setattr(cli.importlib, "import_module", fake_import)
    assert cli.main([command]) == 1
    assert f"not implemented yet ({target})" in capsys.readouterr().err


def test_s00_ac7_import_error_inside_module_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_import(name: str) -> types.ModuleType:
        raise ModuleNotFoundError("No module named 'somedep'", name="somedep")

    monkeypatch.setattr(cli.importlib, "import_module", fake_import)
    with pytest.raises(ModuleNotFoundError):
        cli.main(["ingest", "--all"])

    def fake_import_error(name: str) -> types.ModuleType:
        raise ImportError("cannot import name 'x'")

    monkeypatch.setattr(cli.importlib, "import_module", fake_import_error)
    with pytest.raises(ImportError):
        cli.main(["serve"])


@pytest.mark.parametrize(("argv", "code"), [([], 2), (["bogus"], 2), (["--help"], 0), (["-h"], 0)])
def test_s00_ac7_usage(argv: list[str], code: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(argv) == code
    captured = capsys.readouterr()
    text = captured.out + captured.err
    for command in COMMANDS:
        assert command in text


def test_s00_ac7_help_after_command_passes_through(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _inject(monkeypatch, "contact_search.bootstrap.eval")
    assert cli.main(["eval", "--help", "--gate"]) == 0
    assert calls == [["--help", "--gate"]]


def test_s00_ac7_console_script_help() -> None:
    hcs = Path(sys.executable).parent / "hcs"
    result = subprocess.run([str(hcs), "--help"], capture_output=True, text=True, cwd=REPO_ROOT)
    assert result.returncode == 0
    assert "synth" in result.stdout
