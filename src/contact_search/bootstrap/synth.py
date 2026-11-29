"""``hcs synth --seed <n> [--batch 1|2]``: composition root of the synthetic generator (ARCH-06).

The only module that reads settings for synth and the only importer of ``contact_search.synth``
(ARCH-07b). It imports only the stdlib, ``pydantic``, ``contact_search.config`` and
``contact_search.synth``, never ``bootstrap.common``, so no database or model client is loaded
(S01-AC-31). It never prints a token: the summary is built from ``RunSummary`` alone.
"""

import argparse
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import TextIO

from pydantic import ValidationError

from contact_search.config import Settings
from contact_search.synth.generate import RunSummary, SynthInvariantError, run
from contact_search.synth.model import Params
from contact_search.synth.writer import SynthWriteError


def _seed(raw: str) -> int:
    try:
        value = int(raw, 10)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a non-negative integer") from None
    if value < 0:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hcs synth", description="Generate the seeded synthetic warehouse."
    )
    parser.add_argument("--seed", type=_seed, required=True, help="non-negative integer seed")
    parser.add_argument("--batch", type=int, choices=(1, 2), default=1, help="warehouse state")
    return parser


def _summary_lines(s: RunSummary) -> list[str]:
    lines = [
        f"synth seed={s.seed} today={s.today} batch={s.batch} data_dir={s.data_dir}",
        f"tenants={s.tenants} agents={s.agents} contacts={s.contacts} users={s.users}",
    ]
    lines.extend(
        f"source={src.source} rows={src.rows} corrupt={src.corrupt} injection={src.injection}"
        for src in s.sources
    )
    lines.append(f"planted_cases={s.planted_cases} planted_digest={s.planted_digest}")
    return lines


def _fail(err: TextIO, message: str) -> int:
    err.write(f"synth: {message}\n")
    return 1


def main(argv: Sequence[str]) -> int:
    try:
        args = _parser().parse_args(list(argv))
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    try:
        settings = Settings(_env_file=".env")
    except ValidationError as exc:
        fields = sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]})
        if "today" in fields:
            return _fail(sys.stderr, "invalid HCS_TODAY")
        names = ", ".join(f"HCS_{f.upper()}" for f in fields) or "settings"
        return _fail(sys.stderr, f"invalid {names}")

    today: date = settings.today or datetime.now(UTC).date()
    params = Params(
        seed=args.seed,
        today=today,
        batch=args.batch,
        query_max_len=settings.query_max_len,
    )
    try:
        summary = run(params, settings.data_dir)
    except SynthInvariantError as exc:
        return _fail(sys.stderr, str(exc))
    except SynthWriteError as exc:
        return _fail(sys.stderr, str(exc))

    sys.stdout.write("".join(line + "\n" for line in _summary_lines(summary)))
    return 0
