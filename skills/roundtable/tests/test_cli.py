"""Tests for the interactive CLI helpers (no network)."""

from __future__ import annotations

import io

from roundtable import cli


class TtyStdin(io.StringIO):
    """StringIO that pretends to be an interactive terminal."""

    def isatty(self) -> bool:
        return True


def fake_inputs(answers: list[str]):
    iterator = iter(answers)
    prompts: list[str] = []

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return next(iterator)

    return fake_input, prompts


def test_prompt_topic_reprompts_until_non_empty(monkeypatch, capsys) -> None:
    fake_input, _ = fake_inputs(["", "   ", " Real question? "])
    monkeypatch.setattr("builtins.input", fake_input)

    assert cli._prompt_topic() == "Real question?"
    assert "please enter a question" in capsys.readouterr().err


def test_prompt_int_accepts_default(monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    assert cli._prompt_int("Nr agents", 3, 2, 6) == 3


def test_prompt_int_reprompts_on_bad_values(monkeypatch, capsys) -> None:
    fake_input, _ = fake_inputs(["many", "1", "7", "4"])
    monkeypatch.setattr("builtins.input", fake_input)

    assert cli._prompt_int("Nr agents", 3, 2, 6) == 4
    err = capsys.readouterr().err
    assert "whole number" in err
    assert err.count("between 2 and 6") == 2


def test_bare_run_prompts_for_all_three(monkeypatch) -> None:
    monkeypatch.setattr(cli.sys, "stdin", TtyStdin())
    fake_input, prompts = fake_inputs(["Discuss X?", "4", "2"])
    monkeypatch.setattr("builtins.input", fake_input)

    args = cli.build_parser().parse_args([])
    assert cli._resolve_run_options(args) == ("Discuss X?", 4, 2)
    assert prompts == ["Question: ", "Nr agents [3]: ", "Max rounds [6]: "]


def test_flags_skip_their_prompts(monkeypatch) -> None:
    monkeypatch.setattr(cli.sys, "stdin", TtyStdin())
    fake_input, prompts = fake_inputs(["Discuss X?", "2"])
    monkeypatch.setattr("builtins.input", fake_input)

    args = cli.build_parser().parse_args(["--agents", "5"])
    assert cli._resolve_run_options(args) == ("Discuss X?", 5, 2)
    assert prompts == ["Question: ", "Max rounds [6]: "]


def test_piped_topic_needs_no_prompts(monkeypatch) -> None:
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("piped topic"))

    args = cli.build_parser().parse_args([])
    assert cli._resolve_run_options(args) == ("piped topic", 3, 6)


def test_topic_argument_needs_no_prompts(monkeypatch) -> None:
    # A tty alone must not trigger the wizard when a topic argument is present.
    monkeypatch.setattr(cli.sys, "stdin", TtyStdin())

    args = cli.build_parser().parse_args(["given topic"])
    assert cli._resolve_run_options(args) == ("given topic", 3, 6)
