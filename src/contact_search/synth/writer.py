"""All-or-nothing replacement of the artifact set in ``HCS_DATA_DIR`` (S01-AC-30, S01-AC-31).

The only synth module that touches the file system. Staging lives in ``<data_dir>/.synth-tmp/``,
on the same file system as the artifacts so that ``os.replace`` is atomic, and it never survives
a run, successful or failed (PLAN-SPEC-01 Open question 3). Nothing outside the artifact names,
their ``warehouse/`` folder and the staging folder is created, replaced or deleted.
"""

import contextlib
import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Final

STAGING: Final = ".synth-tmp"


class SynthWriteError(Exception):
    """An artifact could not be written; the previous set (or none) is left in place."""

    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        super().__init__(f"cannot write {self.path}")


def _write_synced(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


def _remove_tree(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def _rollback(placed: list[Path], moved: list[tuple[Path, Path]]) -> None:
    """Undo a partial swap: drop every placed new file, then put every old file back."""
    for target in reversed(placed):
        with contextlib.suppress(FileNotFoundError):
            target.unlink()
    for target, backup in reversed(moved):
        os.replace(backup, target)


def write_atomically(data_dir: Path, artifacts: Mapping[str, bytes]) -> None:
    """Replace the artifact set in ``data_dir`` with ``artifacts``, or leave it untouched.

    Raises ``SynthWriteError`` naming the failing path on any ``OSError``.
    """
    data_dir = Path(data_dir)
    staging = data_dir / STAGING
    current: Path = data_dir
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        current = staging
        _remove_tree(staging)
        new_root, old_root = staging / "new", staging / "old"
        for rel, data in artifacts.items():
            current = new_root / rel
            _write_synced(current, data)
    except OSError as exc:
        _cleanup(staging)
        raise SynthWriteError(current) from exc

    placed: list[Path] = []
    moved: list[tuple[Path, Path]] = []
    try:
        for rel in artifacts:
            target = data_dir / rel
            current = target
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                backup = old_root / rel
                backup.parent.mkdir(parents=True, exist_ok=True)
                os.replace(target, backup)
                moved.append((target, backup))
            os.replace(new_root / rel, target)
            placed.append(target)
    except OSError as exc:
        # If the rollback itself fails, the backups under staging are the only copy of the
        # previous set, so staging is kept rather than deleted.
        try:
            _rollback(placed, moved)
        except OSError:
            raise SynthWriteError(current) from exc
        _cleanup(staging)
        raise SynthWriteError(current) from exc
    _cleanup(staging)


def _cleanup(staging: Path) -> None:
    with contextlib.suppress(OSError):
        _remove_tree(staging)
