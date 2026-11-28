"""S00-AC-1: static-check guards run inside the hermetic suite (ARCH-01..08)."""

import ast
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC = REPO_ROOT / "src/contact_search"

# python-architecture skill section 6.2, verbatim tables.
STD = set(sys.stdlib_module_names) | {"__future__", "contact_search"}
ALLOW = {
    "domain": {"pydantic", "rapidfuzz"},
    "ports": set(),
    "ingestion": set(),
    "query": set(),
    "api": {"fastapi", "starlette", "pydantic"},
}
EXCEPT = {
    ("ingestion/chunking.py", "langchain_text_splitters"),
    ("ingestion/extract.py", "pyarrow"),
}


def _third_party_violations(root: Path) -> list[str]:
    bad: list[str] = []
    for pkg, allowed in ALLOW.items():
        mod = root / f"{pkg}.py"
        files = [mod] if mod.exists() else sorted((root / pkg).rglob("*.py"))
        for path in files:
            rel = path.relative_to(root).as_posix()
            for node in ast.walk(ast.parse(path.read_text(), str(path))):
                if isinstance(node, ast.Import):
                    tops = {a.name.split(".")[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    tops = {node.module.split(".")[0]}
                else:
                    continue
                for top in sorted(tops - STD - allowed):
                    if (rel, top) not in EXCEPT:
                        bad.append(f"{rel}:{node.lineno}: imports {top}")
    return bad


def test_s00_ac1_third_party_allowlist() -> None:
    assert _third_party_violations(SRC) == []


def test_s00_ac1_lint_imports_passes() -> None:
    script = Path(sys.executable).parent / "lint-imports"
    result = subprocess.run(
        [str(script)], cwd=REPO_ROOT, capture_output=True, text=True, timeout=300
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]


def test_s00_ac1_no_clock_or_env_in_pure_layers() -> None:
    patterns = [
        re.compile(r"date\.today\(|datetime\.(now|utcnow)\("),
        re.compile(r"os\.(environ|getenv)|BaseSettings|load_dotenv"),
    ]
    targets = [SRC / "domain", SRC / "ingestion", SRC / "query", SRC / "ports.py"]
    hits: list[str] = []
    for target in targets:
        files = [target] if target.is_file() else sorted(target.rglob("*.py"))
        for path in files:
            for i, line in enumerate(path.read_text().splitlines(), 1):
                if any(p.search(line) for p in patterns):
                    hits.append(f"{path.relative_to(SRC)}:{i}")
    assert hits == []
