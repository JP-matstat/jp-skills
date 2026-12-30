"""Console output and markdown transcript rendering."""

from __future__ import annotations

import os
import re
import shutil
import sys
import textwrap
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from .orchestrator import DiscussionResult, Entry, Persona, Verdict

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[36m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"

STOP_LABELS = {
    "concluded": "concluded",
    "stalled": "stalled without consensus",
    "max_rounds": "round limit reached",
    "failed": "failed",
    "interrupted": "interrupted",
}


class ConsoleListener:
    """Streams the discussion to the terminal as it happens."""

    def __init__(
        self,
        *,
        color: bool = True,
        quiet: bool = False,
        stream: TextIO | None = None,
    ) -> None:
        self.stream = stream or sys.stdout
        self.quiet = quiet
        self._tty = self.stream.isatty()
        self.color = bool(color and self._tty and os.environ.get("NO_COLOR") is None)
        self._pending = 0
        self._round: int | None = None
        self._width = max(60, shutil.get_terminal_size((100, 24)).columns)

    # -- helpers -----------------------------------------------------------

    def _paint(self, code: str, text: str) -> str:
        return f"{code}{text}{RESET}" if self.color else text

    def _write(self, text: str = "") -> None:
        print(text, file=self.stream)

    def _clear_pending(self) -> None:
        if self._pending:
            self.stream.write("\r" + " " * self._pending + "\r")
            self.stream.flush()
            self._pending = 0

    # -- listener protocol -------------------------------------------------

    def info(self, message: str) -> None:
        if self.quiet:
            return
        self._clear_pending()
        self._write(self._paint(DIM, f" · {message}"))

    def speaking(self, round_no: int, persona: Persona) -> None:
        if self.quiet or not self._tty:
            return
        line = f"   … {persona.name} is thinking"
        self.stream.write(line)
        self.stream.flush()
        self._pending = len(line)

    def turn(self, entry: Entry) -> None:
        if self.quiet:
            return
        self._clear_pending()
        if entry.round != self._round:
            self._round = entry.round
            self._write()
            self._write(self._paint(BOLD, f"Round {entry.round}"))
        self._write()
        self._write(
            f"   {self._paint(BOLD + CYAN, entry.persona.name)} "
            f"{self._paint(DIM, '· ' + entry.persona.role)}"
        )
        self._write(_wrap(entry.text, self._width))

    def verdict(self, round_no: int, verdict: Verdict) -> None:
        if self.quiet:
            return
        self._clear_pending()
        if verdict.status == "concluded":
            code = GREEN
        elif verdict.status == "stalled":
            code = YELLOW
        else:
            code = DIM
        self._write()
        self._write(
            self._paint(
                code,
                f"   moderator · round {round_no}: {verdict.status} — {verdict.reason}",
            )
        )

    # -- final output ------------------------------------------------------

    def conclusion(self, text: str) -> None:
        self._clear_pending()
        self._write()
        self._write(self._paint(BOLD, "Conclusion"))
        self._write()
        self._write(text.strip() or "(none)")

    def footer(self, message: str) -> None:
        self._write(self._paint(DIM, message))

    def error(self, message: str) -> None:
        self._clear_pending()
        print(self._paint(RED, f"error: {message}"), file=sys.stderr)


def _wrap(text: str, width: int, indent: str = "     ") -> str:
    usable = max(30, width - len(indent))
    lines: list[str] = []
    for raw in text.splitlines():
        if not raw.strip():
            lines.append("")
            continue
        lines.extend(indent + part for part in textwrap.wrap(raw.strip(), width=usable))
    return "\n".join(lines)


def _quote(text: str) -> list[str]:
    return [f"> {line}" if line.strip() else ">" for line in text.splitlines()]


def slugify(text: str, limit: int = 48) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_text).strip("-").lower()
    slug = slug[:limit].rstrip("-")
    return slug or "discussion"


def default_transcript_path(directory: Path, topic: str, when: datetime) -> Path:
    return directory / f"roundtable-{when:%Y%m%d-%H%M%S}-{slugify(topic)}.md"


def format_cost(usd: float) -> str:
    if usd <= 0:
        return "$0.00"
    if usd < 0.01:
        return f"${usd:.6f}"
    return f"${usd:.4f}"


_SECTION_HEADER = re.compile(
    r"^\s*(?:\*\*)?\s*(conclusion|key points|open questions)\s*:?\s*(?:\*\*)?\s*:?\s*(.*)$",
    re.IGNORECASE,
)
_SECTION_KEYS = {
    "conclusion": "conclusion",
    "key points": "key_points",
    "open questions": "open_questions",
}
_BULLET = re.compile(r"^\s*[-*•]\s+(.*)$")


def split_conclusion(text: str) -> tuple[str, list[str], list[str]]:
    """Split the moderator's markdown answer into conclusion, key points and open questions."""
    raw = text.strip()
    if not raw:
        return "", [], []

    parts: dict[str, list[str]] = {"conclusion": [], "key_points": [], "open_questions": []}
    bullets: dict[str, list[str]] = {"key_points": [], "open_questions": []}
    current: str | None = None
    matched_header = False

    for line in raw.splitlines():
        header = _SECTION_HEADER.match(line)
        if header:
            matched_header = True
            current = _SECTION_KEYS[header.group(1).lower()]
            remainder = header.group(2).strip()
            if remainder:
                if current == "conclusion":
                    parts[current].append(remainder)
                else:
                    bullets[current].append(remainder)
            continue
        stripped = line.strip()
        if current is None or not stripped:
            continue
        bullet = _BULLET.match(line)
        if current == "conclusion":
            if bullet:
                parts[current].append(bullet.group(1).strip())
            else:
                parts[current].append(stripped)
        elif bullet:
            bullets[current].append(bullet.group(1).strip())
        elif bullets[current]:
            bullets[current][-1] += " " + stripped
        else:
            bullets[current].append(stripped)

    if not matched_header:
        return raw, [], []
    return (
        " ".join(parts["conclusion"]).strip(),
        [item for item in bullets["key_points"] if item],
        [item for item in bullets["open_questions"] if item],
    )


def summary_payload(
    result: DiscussionResult,
    *,
    transcript_path: Path | None,
    error: str | None = None,
) -> dict[str, Any]:
    """Machine-readable summary of a run, for `--json` and agent consumers."""
    conclusion, key_points, open_questions = split_conclusion(result.conclusion)
    return {
        "topic": result.topic,
        "conclusion": conclusion,
        "raw_conclusion": result.conclusion.strip(),
        "key_points": key_points,
        "open_questions": open_questions,
        "participants": [
            {"name": persona.name, "role": persona.role, "stance": persona.stance}
            for persona in result.personas
        ],
        "moderator_notes": [
            {
                "round": index,
                "status": verdict.status,
                "reason": verdict.reason,
            }
            for index, verdict in enumerate(result.verdicts, start=1)
        ],
        "rounds_held": result.rounds_held,
        "max_rounds": result.max_rounds,
        "stopped_because": result.stopped_because,
        "model": result.model,
        "moderator_model": result.moderator_model,
        "started_at": result.started_at.isoformat(),
        "cost_usd": result.usage.cost_usd,
        "cost_sessions_counted": result.usage.sessions_counted,
        "cost_sessions_total": result.usage.sessions_total,
        "sessions": dict(result.sessions),
        "transcript": str(transcript_path) if transcript_path is not None else None,
        "error": error,
    }


def transcript_markdown(result: DiscussionResult, *, error: str | None = None) -> str:
    """Render a self-contained markdown record of the discussion."""
    lines: list[str] = [f"# Roundtable — {' '.join(result.topic.split())}", ""]
    for topic_line in result.topic.splitlines():
        lines.append(f"> {topic_line}".rstrip())
    lines.append("")
    lines.append(f"- **Started:** {result.started_at.strftime('%Y-%m-%d %H:%M UTC')}")
    lines.append(f"- **Location:** `{result.location}`")
    lines.append(f"- **Model:** `{result.model}`")
    lines.append(f"- **Moderator model:** `{result.moderator_model}`")
    lines.append(
        f"- **Cost:** {format_cost(result.usage.cost_usd)} "
        "(participant sessions; moderator calls not metered)"
    )
    lines.append(
        f"- **Participants:** {len(result.personas)} · **Rounds:** {result.rounds_held} of at most "
        f"{result.max_rounds} · **Stopped because:** "
        f"{STOP_LABELS.get(result.stopped_because, result.stopped_because)}"
    )

    if result.personas:
        lines += ["", "## Participants", ""]
        for persona in result.personas:
            lines.append(f"- **{persona.name}** — {persona.role}. *{persona.stance}*")

    if result.entries:
        lines += ["", "## Discussion"]
        rounds = sorted({entry.round for entry in result.entries})
        for round_no in rounds:
            lines += ["", f"### Round {round_no}", ""]
            for entry in (e for e in result.entries if e.round == round_no):
                lines.append(f"**{entry.persona.name}** *({entry.persona.role})*")
                lines.append("")
                lines.extend(_quote(entry.text))
                lines.append("")

    if result.verdicts:
        lines += ["", "## Moderator notes", ""]
        for index, verdict in enumerate(result.verdicts, start=1):
            lines.append(f"- **Round {index}** — `{verdict.status}` — {verdict.reason}")

    if error:
        lines += ["", "## Error", "", f"> {error}"]

    lines += ["", "## Conclusion", "", result.conclusion.strip() or "_No conclusion was produced._"]

    if result.sessions:
        lines += ["", "## Sessions", ""]
        for name, session_id in result.sessions.items():
            lines.append(f"- {name}: `{session_id}`")

    lines.append("")
    return "\n".join(lines)
