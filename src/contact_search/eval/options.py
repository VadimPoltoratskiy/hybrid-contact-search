"""``hcs eval`` flags (S05-AC-6, S05-AC-16). No I/O and no settings: runs before Atlas is touched.

Only ``--modes``, ``--gate`` and ``--out`` exist. Nothing selects rows, classes, metrics, the
cutoff or the thresholds. argparse never prints or exits here: every problem is a
``UsageError``, which ``bootstrap.eval`` turns into exit 2.
"""

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, NoReturn

ALLOWED_MODES: Final[tuple[str, ...]] = ("lexical", "semantic", "hybrid")
_ALLOWED_TEXT: Final = ", ".join(ALLOWED_MODES)


class UsageError(Exception):
    """A bad flag or value. The message always lists the allowed modes."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"{reason} (allowed modes: {_ALLOWED_TEXT})")


@dataclass(frozen=True)
class EvalOptions:
    modes: tuple[str, ...]
    gate: bool
    out: Path | None


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="hcs eval", add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--modes", default=",".join(ALLOWED_MODES))
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    return parser


def _modes(raw: str) -> tuple[str, ...]:
    items = raw.split(",")
    if any(item == "" for item in items):
        raise UsageError("--modes has an empty item")
    unknown = [item for item in items if item not in ALLOWED_MODES]
    if unknown:
        raise UsageError("--modes has an unknown value")
    if len(set(items)) != len(items):
        raise UsageError("--modes has a duplicate value")
    return tuple(mode for mode in ALLOWED_MODES if mode in items)


def parse_args(argv: Sequence[str]) -> EvalOptions:
    try:
        ns = build_parser().parse_args(list(argv))
    except argparse.ArgumentError as exc:
        raise UsageError(str(exc)) from None
    modes = _modes(ns.modes)
    gate = bool(ns.gate)
    if gate and not {"lexical", "hybrid"} <= set(modes):
        raise UsageError("--gate requires both lexical and hybrid in --modes")
    return EvalOptions(modes=modes, gate=gate, out=ns.out)


def usage_message() -> str:
    return (
        "usage: hcs eval [--modes MODE[,MODE...]] [--gate] [--out PATH]\n"
        f"  --modes  comma-separated subset of {_ALLOWED_TEXT}, no duplicates "
        f"(default: {','.join(ALLOWED_MODES)})\n"
        "  --gate   apply the release gate; requires both lexical and hybrid in --modes\n"
        "  --out    path of the JSON report (default: <HCS_DATA_DIR>/eval_report.json)"
    )
