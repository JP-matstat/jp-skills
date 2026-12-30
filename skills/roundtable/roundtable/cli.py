"""Command-line entry point for the roundtable tool."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .errors import RoundtableError
from .opencode_api import ModelRef, OpencodeAPI
from .orchestrator import Discussion
from .render import (
    ConsoleListener,
    default_transcript_path,
    format_cost,
    summary_payload,
    transcript_markdown,
)

DEFAULT_MODEL = os.environ.get("ROUNDTABLE_MODEL", "opencode-go/deepseek-v4.1-flash")
TOOL_ROOT = Path(__file__).resolve().parent.parent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="roundtable",
        description=(
            "Run a turn-based discussion between several OpenCode agents on a topic. A neutral "
            "moderator decides after each round whether the group has concluded, and writes the "
            "final answer. Run without a topic to be prompted for the question, the number of "
            "agents and the round limit."
        ),
    )
    parser.add_argument(
        "topic",
        nargs="?",
        help="the topic to discuss; omit it to be prompted, or use '-' to read it from stdin",
    )
    parser.add_argument(
        "--agents",
        type=int,
        default=None,
        metavar="N",
        help="number of participants, 2-6 (default: 3, or ask when run without a topic)",
    )
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=None,
        metavar="N",
        help="hard cap on discussion rounds (default: 6, or ask when run without a topic)",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        metavar="PROVIDER/MODEL",
        help=f"participant model, optionally with #variant (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--moderator-model",
        default=None,
        metavar="PROVIDER/MODEL",
        help="moderator model (default: same as --model)",
    )
    parser.add_argument(
        "--turn-timeout",
        type=float,
        default=600.0,
        metavar="SECONDS",
        help="maximum time per agent turn (default: 600)",
    )
    parser.add_argument(
        "--out",
        default=None,
        metavar="PATH",
        help="transcript path (default: ./roundtable-<timestamp>-<slug>.md)",
    )
    parser.add_argument(
        "--no-transcript",
        action="store_true",
        help="do not write a transcript file",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="suppress the live turn-by-turn output",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="disable ANSI colours",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="suppress console output and print one JSON summary object to stdout",
    )
    parser.add_argument(
        "--list-models",
        action="store_true",
        help="list models available at the roundtable location and exit",
    )
    parser.add_argument("--version", action="version", version=f"roundtable {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.turn_timeout <= 0:
        parser.error("--turn-timeout must be positive")
    if args.agents is not None and not 2 <= args.agents <= 6:
        parser.error("--agents must be between 2 and 6")
    if args.max_rounds is not None and args.max_rounds < 1:
        parser.error("--max-rounds must be at least 1")

    try:
        model = ModelRef.parse(args.model)
        moderator_model = (
            ModelRef.parse(args.moderator_model) if args.moderator_model else model
        )
    except ValueError as exc:
        parser.error(str(exc))

    binary = os.environ.get("ROUNDTABLE_OPENCODE", "opencode")
    api = OpencodeAPI(binary=binary)

    if args.list_models:
        try:
            models = api.models(TOOL_ROOT)
        except RoundtableError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        names = sorted(
            f"{item.get('providerID')}/{item.get('id')}"
            for item in models
            if item.get("enabled") is not False
        )
        for name in names:
            print(name)
        return 0

    try:
        topic, agents, max_rounds = _resolve_run_options(args)
    except KeyboardInterrupt:
        print("\ncancelled", file=sys.stderr)
        return 130
    except RoundtableError as exc:
        parser.error(str(exc))

    listener = ConsoleListener(color=not args.no_color, quiet=args.quiet or args.json)
    discussion = Discussion(
        api,
        topic=topic,
        model=model,
        moderator_model=moderator_model,
        location=TOOL_ROOT,
        agents=agents,
        max_rounds=max_rounds,
        turn_timeout=args.turn_timeout,
        listener=listener,
    )

    started = datetime.now(timezone.utc)
    error: str | None = None
    try:
        result = discussion.run()
        exit_code = 0
    except RoundtableError as exc:
        error = str(exc)
        if not args.json:
            listener.error(error)
        result = discussion.build_result(conclusion="", stopped_because="failed")
        exit_code = 1
    except KeyboardInterrupt:
        error = "interrupted by the user"
        if not args.json:
            listener.error(error)
        result = discussion.build_result(conclusion="", stopped_because="interrupted")
        exit_code = 130

    transcript_path: Path | None = None
    transcript_error: str | None = None
    if not args.no_transcript:
        transcript_path = (
            Path(args.out).expanduser()
            if args.out
            else default_transcript_path(Path.cwd(), topic, started)
        )
        try:
            transcript_path.parent.mkdir(parents=True, exist_ok=True)
            transcript_path.write_text(
                transcript_markdown(result, error=error), encoding="utf-8"
            )
        except OSError as exc:
            transcript_error = f"could not write the transcript: {exc}"
            if not args.json:
                listener.error(transcript_error)
            transcript_path = None

    if args.json:
        payload = summary_payload(result, transcript_path=transcript_path, error=error)
        if transcript_error:
            payload["transcript_error"] = transcript_error
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return exit_code

    if result.conclusion:
        listener.conclusion(result.conclusion)
    if result.sessions:
        listener.footer("")
        cost = format_cost(result.usage.cost_usd)
        if result.usage.sessions_counted < result.usage.sessions_total:
            cost += " (partial)"
        listener.footer(f"cost: {cost} (participant sessions)")
        listener.footer(
            "sessions: " + ", ".join(f"{name}={sid}" for name, sid in result.sessions.items())
        )
    if transcript_path is not None:
        listener.footer(f"transcript: {transcript_path}")
    return exit_code


def _resolve_run_options(args: argparse.Namespace) -> tuple[str, int, int]:
    """Return (topic, agents, max_rounds), prompting interactively when run bare."""
    if args.topic is None and sys.stdin.isatty():
        topic = _prompt_topic()
        agents = args.agents if args.agents is not None else _prompt_int("Nr agents", 3, 2, 6)
        max_rounds = (
            args.max_rounds if args.max_rounds is not None else _prompt_int("Max rounds", 6, 1)
        )
        return topic, agents, max_rounds

    topic = _read_topic(args.topic)
    agents = args.agents if args.agents is not None else 3
    max_rounds = args.max_rounds if args.max_rounds is not None else 6
    return topic, agents, max_rounds


def _prompt_topic() -> str:
    while True:
        try:
            raw = input("Question: ")
        except EOFError:
            raise RoundtableError("input closed — cancelled") from None
        topic = raw.strip()
        if topic:
            return topic
        print("  please enter a question", file=sys.stderr)


def _prompt_int(label: str, default: int, minimum: int, maximum: int | None = None) -> int:
    while True:
        try:
            raw = input(f"{label} [{default}]: ")
        except EOFError:
            raise RoundtableError("input closed — cancelled") from None
        text = raw.strip()
        if not text:
            return default
        try:
            value = int(text)
        except ValueError:
            print("  please enter a whole number", file=sys.stderr)
            continue
        if value < minimum or (maximum is not None and value > maximum):
            if maximum is None:
                bounds = f"at least {minimum}"
            else:
                bounds = f"between {minimum} and {maximum}"
            print(f"  please enter a number {bounds}", file=sys.stderr)
            continue
        return value


def _read_topic(argument: str | None) -> str:
    if argument == "-" or argument is None:
        if sys.stdin.isatty():
            raise RoundtableError("no topic given — pass one as an argument or pipe it on stdin")
        topic = sys.stdin.read().strip()
    else:
        topic = argument.strip()
    if not topic:
        raise RoundtableError("the topic is empty")
    return topic
