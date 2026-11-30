"""INF1-AC-1..INF1-AC-5, INF1-AC-7: the git pre-commit gate replaces the Claude PreToolUse hook.

Every subprocess runs with a scrubbed environment (no inherited ``GIT_*`` variables, no global
or system git config) so the test stays safe when the hermetic suite itself runs from the real
pre-commit hook (INF1-AC-7): ``git add`` in ``tmp_path`` never touches the real repo's index,
and a stub ``uv`` first on ``PATH`` means the inner hook never runs the real suite.
"""

import json
import os
import re
import shlex
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
HOOK = REPO_ROOT / ".githooks" / "pre-commit"
GATE_ERE = r"^(src/|tests/|pyproject\.toml$|uv\.lock$)"
EXPECTED_STEPS = [
    "uv run ruff check src tests",
    "uv run ruff format --check src tests",
    "uv run lint-imports",
    "uv run mypy src",
    'uv run pytest -q -m "not integration and not eval"',
]
SEP = "\x1f"
FAIL_MARKER = "STUB-MYPY-FAILURE-MARKER"

STUB_UV = f"""#!/bin/sh
printf '%s\\037' "$@" >> "$UV_STUB_LOG"
printf '\\n' >> "$UV_STUB_LOG"
printf 'HCS_MODEL_PROVIDER=%s\\n' "$HCS_MODEL_PROVIDER" >> "$UV_STUB_LOG"
if [ -n "$UV_STUB_FAIL_ON" ]; then
    for a in "$@"; do
        if [ "$a" = "$UV_STUB_FAIL_ON" ]; then
            echo "{FAIL_MARKER}"
            exit 1
        fi
    done
fi
exit 0
"""


def _clean_env(extra_path: Path | None = None, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env.pop("HCS_MODEL_PROVIDER", None)
    if extra_path is not None:
        env["PATH"] = f"{extra_path}{os.pathsep}{os.environ.get('PATH', '')}"
    env.update(extra)
    return env


class HookRepo:
    def __init__(self, root: Path) -> None:
        self.repo = root / "repo"
        self.bin = root / "bin"
        self.log = root / "uv.log"
        self.repo.mkdir()
        self.bin.mkdir()
        uv = self.bin / "uv"
        uv.write_text(STUB_UV)
        uv.chmod(0o755)
        subprocess.run(
            ["git", "init", "-q"], cwd=self.repo, env=_clean_env(), check=True, timeout=30
        )

    def stage(self, rel: str) -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 1\n")
        subprocess.run(
            ["git", "add", "--", rel], cwd=self.repo, env=_clean_env(), check=True, timeout=30
        )

    def run_hook(self, **extra: str) -> subprocess.CompletedProcess[str]:
        env = _clean_env(self.bin, UV_STUB_LOG=str(self.log), **extra)
        return subprocess.run(
            ["sh", str(HOOK)],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def invocations(self) -> list[tuple[list[str], str]]:
        if not self.log.exists():
            return []
        lines = self.log.read_text().splitlines()
        assert len(lines) % 2 == 0, lines
        calls = []
        for argv_line, env_line in zip(lines[0::2], lines[1::2], strict=True):
            argv = argv_line.split(SEP)
            assert argv[-1] == ""
            calls.append((argv[:-1], env_line))
        return calls


@pytest.fixture
def hook_repo(tmp_path: Path) -> HookRepo:
    return HookRepo(tmp_path)


def _step_argv(step: str) -> list[str]:
    argv = shlex.split(step)
    assert argv[0] == "uv"
    return argv[1:]


def test_inf1_ac1_hook_exists_executable_posix_sh() -> None:
    assert HOOK.is_file()
    assert os.access(HOOK, os.X_OK)
    assert HOOK.stat().st_mode & stat.S_IXUSR
    text = HOOK.read_text()
    assert text.splitlines()[0] == "#!/bin/sh"
    result = subprocess.run(
        ["sh", "-n", str(HOOK)], env=_clean_env(), capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    for bashism in ("[[", "local ", "pipefail", "function ", "$'"):
        assert bashism not in text, bashism
    assert "make hooks" in text
    assert "--no-verify" in text


def test_inf1_ac2_gate_ere_appears_once() -> None:
    assert HOOK.read_text().count(GATE_ERE) == 1


@pytest.mark.parametrize("rel", ["docs/a.md", "srcx/a.py", "sub/pyproject.toml", "README.md"])
def test_inf1_ac2_ungated_paths_skip_checks(hook_repo: HookRepo, rel: str) -> None:
    hook_repo.stage(rel)
    result = hook_repo.run_hook()
    assert result.returncode == 0, result.stdout + result.stderr
    assert not hook_repo.log.exists()


@pytest.mark.parametrize("rel", ["src/a.py", "tests/b.py", "pyproject.toml", "uv.lock"])
def test_inf1_ac2_gated_paths_run_checks(hook_repo: HookRepo, rel: str) -> None:
    hook_repo.stage(rel)
    result = hook_repo.run_hook()
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(hook_repo.invocations()) == len(EXPECTED_STEPS)


def test_inf1_ac3_steps_are_exactly_the_five_in_order() -> None:
    steps = re.findall(r"^run_step '([^']*)'$", HOOK.read_text(), re.MULTILINE)
    assert steps == EXPECTED_STEPS


def test_inf1_ac3_runs_five_steps_in_order(hook_repo: HookRepo) -> None:
    hook_repo.stage("src/a.py")
    result = hook_repo.run_hook()
    assert result.returncode == 0, result.stdout + result.stderr
    calls = hook_repo.invocations()
    assert [argv for argv, _ in calls] == [_step_argv(s) for s in EXPECTED_STEPS]
    assert calls[-1][0] == ["run", "pytest", "-q", "-m", "not integration and not eval"]
    assert all(env_line == "HCS_MODEL_PROVIDER=fake" for _, env_line in calls)


def test_inf1_ac3_stops_at_first_failure(hook_repo: HookRepo) -> None:
    hook_repo.stage("src/a.py")
    result = hook_repo.run_hook(UV_STUB_FAIL_ON="mypy")
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "uv run mypy src" in output
    assert "FAILED" in output
    assert FAIL_MARKER in output
    calls = hook_repo.invocations()
    assert [argv for argv, _ in calls] == [_step_argv(s) for s in EXPECTED_STEPS[:4]]


def _make_n(target: str) -> str:
    return subprocess.run(
        ["make", "-n", target],
        cwd=REPO_ROOT,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    ).stdout


def test_inf1_ac4_make_hooks_target() -> None:
    assert "git config core.hooksPath .githooks" in _make_n("hooks")
    out = _make_n("sync")
    hooks_at = out.find("git config core.hooksPath .githooks")
    assert 0 <= hooks_at < out.find("uv sync --locked")


def test_inf1_ac5_claude_gate_removed() -> None:
    settings = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text())
    hooks = settings.get("hooks", {})
    assert "PreToolUse" not in hooks
    assert "Stop" in hooks
    assert not (REPO_ROOT / ".claude" / "hooks" / "pretooluse-commit-gate.mjs").exists()
    assert (REPO_ROOT / ".claude" / "hooks" / "stop-engineering-insights.mjs").exists()
