"""S00-AC-1 (configuration) and S00-AC-15 (compose, .env.example, Makefile, .gitignore)."""

import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]

A8_RUNTIME = {
    "fastapi",
    "uvicorn",
    "pydantic",
    "pydantic-settings",
    "pymongo",
    "pyarrow",
    "rapidfuzz",
    "langchain-core",
    "langchain-openai",
    "langchain-text-splitters",
}
A8_DEV = {
    "pytest",
    "pytest-asyncio",
    "pytest-socket",
    "httpx",
    "ruff",
    "mypy",
    "import-linter",
}
SKELETON = [
    "src/contact_search/__init__.py",
    "src/contact_search/domain/__init__.py",
    "src/contact_search/adapters/__init__.py",
    "src/contact_search/adapters/mongo/__init__.py",
    "src/contact_search/bootstrap/__init__.py",
    "src/contact_search/ingestion/__init__.py",
    "src/contact_search/query/__init__.py",
    "src/contact_search/api/__init__.py",
    "src/contact_search/synth/__init__.py",
    "src/contact_search/eval/__init__.py",
    "tests/__init__.py",
    "tests/fakes/__init__.py",
    "tests/unit/__init__.py",
    "tests/integration/__init__.py",
    "tests/eval/__init__.py",
]
SECRET_PATTERNS = [
    re.compile(r"sk-(proj-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"(secret|key|token|password)\s*[:=]\s*['\"][^'\"]{8,}", re.IGNORECASE),
    re.compile(r"mongodb(\+srv)?://[^:/]+:[^@]+@"),
    re.compile(r"-----BEGIN .* PRIVATE KEY-----"),
    re.compile(r"gh[ps]_[A-Za-z0-9]{36,}"),
]


def _pyproject() -> dict[str, Any]:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())


def _split_pin(spec: str) -> tuple[str, str, str]:
    m = re.fullmatch(r"([A-Za-z0-9_.-]+)\s*(==|>=|<=|~=|!=|>|<)?\s*(.*)", spec)
    assert m is not None, spec
    return m.group(1).lower(), m.group(2) or "", m.group(3)


# ---------------------------------------------------------------- S00-AC-1


def test_s00_ac1_pyproject_pins_only_allowed_dependencies() -> None:
    data = _pyproject()
    runtime = [_split_pin(s) for s in data["project"]["dependencies"]]
    dev = [_split_pin(s) for s in data["dependency-groups"]["dev"]]
    for name, op, version in runtime + dev:
        assert op == "==", f"{name} must be an exact pin"
        assert re.fullmatch(r"\d+(\.\d+)*", version), name
    assert {n for n, _, _ in runtime} == A8_RUNTIME
    assert {n for n, _, _ in dev} == A8_DEV
    declared = {n for n, _, _ in runtime + dev}
    for banned in ("faker", "tiktoken", "langchain-mongodb"):
        assert banned not in declared
    assert not any("geohash" in n for n in declared)
    assert data["project"]["scripts"]["hcs"] == "contact_search.cli:main"


def test_s00_ac1_pytest_and_marker_config() -> None:
    ini = _pyproject()["tool"]["pytest"]["ini_options"]
    addopts = ini["addopts"].split()
    for flag in ("--disable-socket", "--allow-unix-socket", "--import-mode=importlib"):
        assert flag in addopts
    assert "--strict-markers" in addopts
    markers = {m.split(":", 1)[0].strip() for m in ini["markers"]}
    assert markers == {"integration", "eval"}
    assert ini["asyncio_mode"] == "auto"


def test_s00_ac1_importlinter_contract_names() -> None:
    contracts = _pyproject()["tool"]["importlinter"]["contracts"]
    ids = [c["name"].split()[0] for c in contracts]
    assert ids == [
        "ARCH-01",
        "ARCH-02",
        "ARCH-03a",
        "ARCH-03b",
        "ARCH-04",
        "ARCH-05",
        "ARCH-06",
        "ARCH-07a",
        "ARCH-07b",
        "ARCH-08",
    ]
    ignores = [(c["name"].split()[0], i) for c in contracts for i in c.get("ignore_imports", [])]
    assert ignores == [
        ("ARCH-03a", "contact_search.ingestion.chunking -> langchain_text_splitters"),
        ("ARCH-03a", "contact_search.ingestion.extract -> pyarrow"),
    ]
    by_id = {c["name"].split()[0]: c for c in contracts}
    assert "tiktoken" in by_id["ARCH-01"]["forbidden_modules"]
    assert "tiktoken" in by_id["ARCH-02"]["forbidden_modules"]


def test_s00_ac1_package_skeleton_is_empty() -> None:
    for rel in SKELETON:
        path = REPO_ROOT / rel
        assert path.is_file(), rel
        assert path.stat().st_size == 0, rel
    static = REPO_ROOT / "src/contact_search/api/static"
    assert not (static / "__init__.py").exists()


# ---------------------------------------------------------------- S00-AC-15


def test_s00_ac15_compose_pinned_and_loopback() -> None:
    text = (REPO_ROOT / "docker-compose.yml").read_text()
    images = re.findall(r"^\s*image:\s*(\S+)", text, re.MULTILINE)
    assert len(images) == 1
    assert re.fullmatch(r"mongodb/mongodb-atlas-local:8\.0\.\d+@sha256:[0-9a-f]{64}", images[0])
    assert "latest" not in images[0]
    ports = re.findall(r"^\s*-\s*\"?([0-9.]+:\d+:\d+)\"?", text, re.MULTILINE)
    assert ports
    assert all(p.startswith("127.0.0.1:") for p in ports)
    assert re.search(r"^\s*healthcheck:", text, re.MULTILINE)


def test_s00_ac15_env_example_lists_every_setting() -> None:
    from contact_search.config import Settings

    text = (REPO_ROOT / ".env.example").read_text()
    for name in Settings.model_fields:
        if name == "openai_api_key":
            continue
        assert f"HCS_{name.upper()}" in text, name
    assert re.search(r"^OPENAI_API_KEY=$", text, re.MULTILINE)
    assert "HCS_OPENAI_API_KEY" not in text
    for line in text.splitlines():
        for pattern in SECRET_PATTERNS:
            assert not pattern.search(line), line


def test_s00_ac15_makefile_e2e_sequence() -> None:
    out = subprocess.run(
        ["make", "-n", "e2e"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout
    needles = [
        "synth --seed 42",
        "indexes apply --wait",
        "seed contacts",
        "ingest --all",
        "ingest --all",
        "ingest --all --retry-window",
        "indexes wait",
        "-m integration",
        "serve",
        "eval --modes lexical,semantic,hybrid --gate",
    ]
    pos = 0
    for needle in needles:
        found = out.find(needle, pos)
        assert found >= 0, f"{needle!r} missing or out of order"
        pos = found + len(needle)
    assert out.count("ingest --all") == 3


def _e2e_recipe_lines() -> list[str]:
    lines = (REPO_ROOT / "Makefile").read_text().splitlines()
    start = lines.index("e2e:")
    recipe: list[str] = []
    for line in lines[start + 1 :]:
        if not line.startswith("\t"):
            break
        recipe.append(line[1:])
    return recipe


def test_s00_ac15_makefile_e2e_single_shell() -> None:
    text = (REPO_ROOT / "Makefile").read_text()
    assert ".ONESHELL" not in text
    assert ".SHELLFLAGS" not in text
    recipe = _e2e_recipe_lines()
    assert len(recipe) > 10
    assert recipe[0].startswith("set -euo pipefail;")
    for line in recipe[:-1]:
        assert line.endswith("\\"), line
    assert not recipe[-1].endswith("\\")
    for line in recipe:
        assert "#" not in line, line
    joined = "\n".join(recipe)
    retry = joined.index("--retry-window")
    assert 0 <= joined.index('test -n "$$RUN1"') < retry
    assert 0 <= joined.index('test -n "$$D1"') < retry


def test_s00_ac15_gitignore_covers_data() -> None:
    lines = {line.strip() for line in (REPO_ROOT / ".gitignore").read_text().splitlines()}
    assert "data/" in lines
    assert ".env" in lines
