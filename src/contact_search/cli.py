"""``hcs`` entry point: lazy dispatch to ``contact_search.bootstrap.<x>:main``. No logic.

Imports nothing from ``contact_search`` (ARCH-06); targets are reached by string only. Every
target gets the arguments after ``hcs <command>``, except ``bootstrap.indexes``, which serves
two commands and gets the command word first.
"""

import importlib
import sys
from collections.abc import Callable, Sequence
from typing import Final, cast

DISPATCH: Final[dict[str, str]] = {
    "synth": "contact_search.bootstrap.synth",
    "indexes": "contact_search.bootstrap.indexes",
    "seed": "contact_search.bootstrap.indexes",
    "ingest": "contact_search.bootstrap.ingest",
    "serve": "contact_search.bootstrap.api",
    "eval": "contact_search.bootstrap.eval",
}
_WITH_COMMAND_WORD: Final = frozenset({"contact_search.bootstrap.indexes"})

USAGE: Final = """usage: hcs <command> [args...]

commands:
  synth     generate the seeded synthetic warehouse (hcs synth --seed 42)
  indexes   apply or wait for the Atlas indexes (hcs indexes apply --wait | hcs indexes wait)
  seed      load contacts into Atlas (hcs seed contacts)
  ingest    run the ingestion pipeline (hcs ingest --all [--retry-window RUN_ID])
  serve     start the search API and UI (hcs serve)
  eval      run the golden-set evaluation (hcs eval --modes lexical,semantic,hybrid --gate)
"""


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help"):
        sys.stdout.write(USAGE)
        return 0
    if not args or args[0] not in DISPATCH:
        sys.stderr.write(USAGE)
        return 2
    command, rest = args[0], args[1:]
    target = DISPATCH[command]
    try:
        module = importlib.import_module(target)
    except ModuleNotFoundError as exc:
        if exc.name != target:
            raise
        sys.stderr.write(f"hcs {command}: not implemented yet ({target})\n")
        return 1
    entry = cast(Callable[[list[str]], int], module.main)
    forwarded = [command, *rest] if target in _WITH_COMMAND_WORD else rest
    return int(entry(forwarded))
