"""P05-T2: ``hcs eval`` flag parsing (S05-AC-6, S05-AC-16)."""

import argparse
from pathlib import Path

import pytest

from contact_search.eval import options
from contact_search.eval.options import UsageError, parse_args, usage_message

BAD_ARGV = [
    ["--modes", "semantic", "--gate"],
    ["--modes", "lexical", "--gate"],
    ["--modes", "hybrid", "--gate"],
    ["--modes", "foo"],
    ["--modes", "lexical,lexical"],
    ["--modes", "Hybrid"],
    ["--modes", ""],
    ["--modes", "lexical,,hybrid"],
    ["--k", "5"],
    ["--mod", "lexical"],
    ["-h"],
    ["--help"],
    ["extra"],
    ["--modes"],
]


@pytest.mark.parametrize("argv", BAD_ARGV, ids=[" ".join(a) or "empty" for a in BAD_ARGV])
def test_s05_ac16_usage_errors_name_allowed_modes(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(UsageError) as info:
        parse_args(argv)
    assert "lexical, semantic, hybrid" in str(info.value)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_s05_ac16_usage_message_names_values_and_gate_rule() -> None:
    text = usage_message()
    assert "lexical, semantic, hybrid" in text
    assert "--gate" in text
    assert "requires both lexical and hybrid" in text


def test_s05_ac6_only_three_flags() -> None:
    parser = options.build_parser()
    strings = {s for action in parser._actions for s in action.option_strings}
    assert strings == {"--modes", "--gate", "--out"}
    assert all(action.option_strings for action in parser._actions)  # no positionals
    assert not any(isinstance(a, argparse._HelpAction) for a in parser._actions)


def test_s05_ac6_modes_reordered_and_default() -> None:
    assert parse_args(["--modes", "hybrid,lexical"]).modes == ("lexical", "hybrid")
    assert parse_args(["--modes", "hybrid,semantic,lexical"]).modes == (
        "lexical",
        "semantic",
        "hybrid",
    )
    default = parse_args([])
    assert default == options.EvalOptions(
        modes=("lexical", "semantic", "hybrid"), gate=False, out=None
    )
    gated = parse_args(["--modes", "lexical,hybrid", "--gate", "--out", "r.json"])
    assert gated.gate is True
    assert gated.out == Path("r.json")
