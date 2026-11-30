"""P05-T4: the hand-labelled golden file is frozen by its pinned SHA-256 (S05-AC-5, P7).

Changing ``eval/golden_hand.jsonl`` fails this test until ``GOLDEN_HAND_SHA256`` is changed in
the same reviewed diff, which needs user approval (CLAUDE.md "Do not touch").
"""

from pathlib import Path

from contact_search.eval.golden import default_golden_path, file_sha256

GOLDEN_HAND_SHA256 = "0a13cba247986cda3b289a1870279a1116d781e36491f34a5eeff2acf9b5806f"


def test_s05_ac5_hand_file_matches_pinned_sha256() -> None:
    path = default_golden_path()
    assert path.is_file()
    assert path.parent.name == "eval"
    assert file_sha256(path) == GOLDEN_HAND_SHA256


def test_s05_ac5_one_flipped_byte_breaks_the_pin(tmp_path: Path) -> None:
    data = bytearray(default_golden_path().read_bytes())
    data[len(data) // 2] ^= 0x01
    copy = tmp_path / "golden_hand.jsonl"
    copy.write_bytes(bytes(data))
    assert file_sha256(copy) != GOLDEN_HAND_SHA256


def test_s05_ac5_file_bytes_are_lf_terminated_utf8() -> None:
    raw = default_golden_path().read_bytes()
    raw.decode("utf-8")
    assert raw.endswith(b"\n")
    assert b"\r" not in raw
