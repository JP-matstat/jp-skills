"""Tests for the interactive CLI helpers (no network)."""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone

from roundtable import cli
from roundtable.orchestrator import DiscussionResult, Persona, Usage, Verdict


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


def test_json_flag_is_parsed() -> None:
    args = cli.build_parser().parse_args(["--json", "given topic"])
    assert args.json is True


def test_json_mode_prints_only_json(monkeypatch, capsys, tmp_path) -> None:
    class FakeAPI:
        def __init__(self, binary: str = "opencode") -> None:
            self.binary = binary

    class FakeDiscussion:
        def __init__(self, api, **kwargs) -> None:
            self.kwargs = kwargs

        def run(self) -> DiscussionResult:
            persona = Persona("Olof", "engineer", "prefers simple systems.")
            return DiscussionResult(
                topic="Topic",
                personas=[persona],
                entries=[],
                verdicts=[Verdict("concluded", "agreement")],
                conclusion=(
                    "**Conclusion:** Keep it.\n"
                    "**Key points:**\n- One.\n"
                    "**Open questions:**"
                ),
                sessions={"Olof": "ses_1"},
                rounds_held=1,
                max_rounds=2,
                stopped_because="concluded",
                model="test/model",
                moderator_model="test/model",
                location="/tmp/roundtable",
                started_at=datetime(2026, 10, 18, 21, 0, tzinfo=timezone.utc),
                usage=Usage(cost_usd=0.001, sessions_counted=1, sessions_total=1),
            )

    monkeypatch.setattr(cli, "OpencodeAPI", FakeAPI)
    monkeypatch.setattr(cli, "Discussion", FakeDiscussion)
    out = tmp_path / "transcript.md"

    assert cli.main(["--json", "--out", str(out), "Topic"]) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["conclusion"] == "Keep it."
    assert payload["key_points"] == ["One."]
    assert payload["open_questions"] == []
    assert payload["sessions"] == {"Olof": "ses_1"}
    assert payload["transcript"] == str(out)
    assert payload["error"] is None
    assert out.exists()
