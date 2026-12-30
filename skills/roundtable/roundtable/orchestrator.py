"""Orchestration of the roundtable: personas, turns, moderation, synthesis."""

from __future__ import annotations

import difflib
import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from . import prompts
from .errors import ApiError, RoundtableError
from .opencode_api import ModelRef, OpencodeAPI

PARTICIPANT_AGENT = "roundtable"
VERDICT_STATUSES = ("concluded", "progressing", "stalled")
PARTICIPANT_NAMES = ("Olof", "Leif", "Sven", "Knut", "Hans", "Hugo")
MIN_AGENTS = 2
MAX_AGENTS = len(PARTICIPANT_NAMES)
LOCATION_BOOT_TIMEOUT = 6.0
LOCATION_BOOT_POLL = 0.3
_NEGATION_BEFORE = re.compile(
    r"\b(?:not|no|never|without|cannot|can't|isn't|aren't|hasn't|haven't|won't|doesn't|don't)\b"
    r"[\w\s'’\-]{0,24}$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Persona:
    name: str
    role: str
    stance: str


@dataclass(frozen=True)
class Entry:
    round: int
    persona: Persona
    text: str


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str


@dataclass
class Usage:
    """Cost total reported by OpenCode for the participant sessions."""

    cost_usd: float = 0.0
    sessions_counted: int = 0
    sessions_total: int = 0


@dataclass
class DiscussionResult:
    topic: str
    personas: list[Persona]
    entries: list[Entry]
    verdicts: list[Verdict]
    conclusion: str
    sessions: dict[str, str]
    rounds_held: int
    max_rounds: int
    stopped_because: str
    model: str
    moderator_model: str
    location: str
    started_at: datetime
    usage: Usage = field(default_factory=Usage)


class Listener(Protocol):
    """Receives live events while the discussion runs."""

    def info(self, message: str) -> None: ...

    def speaking(self, round_no: int, persona: Persona) -> None: ...

    def turn(self, entry: Entry) -> None: ...

    def verdict(self, round_no: int, verdict: Verdict) -> None: ...


class NullListener:
    """Listener that ignores everything (useful for tests and quiet runs)."""

    def info(self, message: str) -> None:
        pass

    def speaking(self, round_no: int, persona: Persona) -> None:
        pass

    def turn(self, entry: Entry) -> None:
        pass

    def verdict(self, round_no: int, verdict: Verdict) -> None:
        pass


FALLBACK_ROLES: tuple[tuple[str, str], ...] = (
    (
        "domain expert",
        "favours the most effective practical course of action and knows the field's constraints.",
    ),
    (
        "critical reviewer",
        "hunts for hidden assumptions, risks and failure modes before agreeing to anything.",
    ),
    (
        "operations lead",
        "cares about feasibility, cost and what could go wrong in execution.",
    ),
    (
        "evidence specialist",
        "insists on data and carefully separates fact from opinion.",
    ),
    (
        "affected stakeholder",
        "speaks for the people affected by the decision, not only the decision-makers.",
    ),
    (
        "pattern analyst",
        "brings analogies and precedent from similar situations in the past.",
    ),
)


def fallback_personas(count: int, *, start: int = 0) -> list[Persona]:
    """Generic roles/stances, named from the fixed participant list."""
    personas: list[Persona] = []
    for offset in range(count):
        index = start + offset
        if index >= len(PARTICIPANT_NAMES):
            break
        role, stance = FALLBACK_ROLES[index]
        personas.append(Persona(name=PARTICIPANT_NAMES[index], role=role, stance=stance))
    return personas


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    return stripped.strip()


def extract_json_array(text: str) -> list[Any]:
    stripped = _strip_fences(text)
    start, end = stripped.find("["), stripped.rfind("]")
    if start == -1 or end <= start:
        raise ValueError("no JSON array found in model output")
    data = json.loads(stripped[start : end + 1])
    if not isinstance(data, list):
        raise ValueError("model output was JSON but not an array")  # noqa: TRY004
    return data


def extract_json_object(text: str) -> dict[str, Any]:
    stripped = _strip_fences(text)
    start, end = stripped.find("{"), stripped.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found in model output")
    data = json.loads(stripped[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("model output was JSON but not an object")  # noqa: TRY004
    return data


def one_line(text: str, limit: int = 70) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "…"


class Discussion:
    """Runs one roundtable discussion from persona design to final conclusion."""

    def __init__(
        self,
        api: OpencodeAPI,
        *,
        topic: str,
        model: ModelRef,
        location: Path,
        moderator_model: ModelRef | None = None,
        agents: int = 3,
        max_rounds: int = 6,
        turn_timeout: float = 600.0,
        listener: Listener | None = None,
        personas: Sequence[Persona] | None = None,
        participant_agent: str = PARTICIPANT_AGENT,
    ) -> None:
        if not MIN_AGENTS <= agents <= MAX_AGENTS:
            raise ValueError(
                f"a roundtable needs between {MIN_AGENTS} and {MAX_AGENTS} participants"
            )
        if max_rounds < 1:
            raise ValueError("max_rounds must be at least 1")
        self.api = api
        self.topic = topic.strip()
        self.model = model
        self.moderator_model = moderator_model or model
        self.location = Path(location)
        self.agents = agents
        self.max_rounds = max_rounds
        self.turn_timeout = turn_timeout
        self.listener: Listener = listener or NullListener()
        self.participant_agent = participant_agent
        self.personas: list[Persona] = list(personas) if personas else []
        self.entries: list[Entry] = []
        self.verdicts: list[Verdict] = []
        self.sessions: dict[str, str] = {}
        self.rounds_held = 0
        self.started_at = datetime.now(timezone.utc)
        self.usage = Usage()

    # -- public ------------------------------------------------------------

    def run(self) -> DiscussionResult:
        self._preflight()
        if not self.personas:
            self.personas = self._design_personas()
        self._announce()

        last_turn: dict[str, int] = {persona.name: 0 for persona in self.personas}
        spoken: set[str] = set()
        stopped_because = "max_rounds"
        conclusion = ""

        try:
            self._open_sessions()
            for round_no in range(1, self.max_rounds + 1):
                self.rounds_held = round_no
                last_verdict = self.verdicts[-1] if self.verdicts else None
                for persona in self._speaking_order(round_no):
                    increment = self.entries[last_turn[persona.name] :]
                    opening = persona.name not in spoken
                    message = self._compose_turn_message(
                        persona, round_no, increment, opening, last_verdict
                    )
                    self.listener.speaking(round_no, persona)
                    try:
                        text = self.api.take_turn(
                            self.sessions[persona.name], message, self.turn_timeout
                        )
                    except RoundtableError as exc:
                        raise RoundtableError(
                            f"{persona.name} could not answer in round {round_no}: {exc}"
                        ) from exc
                    entry = Entry(round=round_no, persona=persona, text=text)
                    self.entries.append(entry)
                    last_turn[persona.name] = len(self.entries)
                    spoken.add(persona.name)
                    self.listener.turn(entry)

                verdict = self._moderate(round_no)
                self.verdicts.append(verdict)
                self.listener.verdict(round_no, verdict)
                if verdict.status in ("concluded", "stalled"):
                    stopped_because = verdict.status
                    break

            conclusion = self._synthesise(stopped_because)
        finally:
            self._collect_usage()

        return self.build_result(conclusion=conclusion, stopped_because=stopped_because)

    def _collect_usage(self) -> None:
        """Total the cost OpenCode reports for the participant sessions."""
        usage = Usage(sessions_total=len(self.sessions))
        for session_id in self.sessions.values():
            try:
                usage.cost_usd += self.api.session_cost(session_id)
            except RoundtableError:
                continue
            usage.sessions_counted += 1
        if usage.sessions_counted < usage.sessions_total:
            self.listener.info(
                f"cost unavailable for {usage.sessions_total - usage.sessions_counted} "
                "participant session(s)"
            )
        self.usage = usage

    def build_result(self, *, conclusion: str, stopped_because: str) -> DiscussionResult:
        return DiscussionResult(
            topic=self.topic,
            personas=list(self.personas),
            entries=list(self.entries),
            verdicts=list(self.verdicts),
            conclusion=conclusion,
            sessions=dict(self.sessions),
            rounds_held=self.rounds_held,
            max_rounds=self.max_rounds,
            stopped_because=stopped_because,
            model=str(self.model),
            moderator_model=str(self.moderator_model),
            location=str(self.location),
            started_at=self.started_at,
            usage=self.usage,
        )

    # -- setup -------------------------------------------------------------

    def _preflight(self) -> None:
        try:
            self.api.server_info()
        except ApiError as exc:
            raise RoundtableError(
                f"cannot reach the OpenCode service ({exc}). Check `opencode service status`."
            ) from exc

        agents = self._load_agent_ids()
        if self.participant_agent not in agents:
            raise RoundtableError(
                f"OpenCode agent {self.participant_agent!r} is not defined for {self.location}. "
                "It should be declared in that directory's opencode.json. If you just edited the "
                "config, reload the service with `opencode api post /api/location/reload` or "
                "restart OpenCode."
            )

        available = {
            f"{model.get('providerID')}/{model.get('id')}"
            for model in self.api.models(self.location)
            if model.get("enabled") is not False
        }
        self._require_model(self.model, available)
        if self.moderator_model != self.model:
            self._require_model(self.moderator_model, available)

    def _load_agent_ids(self) -> set[str]:
        """Return the agent ids at the location, waiting for a cold location to boot.

        When OpenCode has unloaded a location (e.g. after idleness), the first catalogue
        request can return before the project's config is merged, so the custom agent is
        briefly missing. Poll briefly instead of failing.
        """
        deadline = time.monotonic() + LOCATION_BOOT_TIMEOUT
        announced = False
        while True:
            try:
                ids = {str(agent.get("id")) for agent in self.api.agents(self.location)}
            except ApiError:
                if time.monotonic() >= deadline:
                    raise
                ids = set()
            if self.participant_agent in ids or time.monotonic() >= deadline:
                return ids
            if not announced:
                self.listener.info("waiting for the OpenCode location to finish loading…")
                announced = True
            time.sleep(LOCATION_BOOT_POLL)

    def _require_model(self, model: ModelRef, available: set[str]) -> None:
        if model.base in available:
            return
        suggestions = difflib.get_close_matches(model.base, sorted(available), n=4, cutoff=0.5)
        hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
        raise RoundtableError(
            f"model {model.base!r} is not available at {self.location}.{hint} "
            "List available models with `roundtable --list-models`."
        )

    def _design_personas(self) -> list[Persona]:
        try:
            raw = self.api.generate(prompts.persona_design(self.topic, self.agents), self.model)
            items = extract_json_array(raw)
        except (RoundtableError, ValueError) as exc:
            self.listener.info(f"could not design personas ({exc}); using generic roles")
            return fallback_personas(self.agents)

        personas: list[Persona] = []
        for item in items:
            if len(personas) == self.agents:
                break
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "participant").strip() or "participant"
            stance = str(item.get("stance") or "").strip() or "has no stated prior position."
            personas.append(
                Persona(name=PARTICIPANT_NAMES[len(personas)], role=role, stance=stance)
            )

        if len(personas) < self.agents:
            personas.extend(fallback_personas(self.agents - len(personas), start=len(personas)))
        return personas

    def _announce(self) -> None:
        self.listener.info(f"topic: {one_line(self.topic, 100)}")
        self.listener.info(f"location: {self.location}")
        self.listener.info(f"model: {self.model} · moderator: {self.moderator_model}")
        for persona in self.personas:
            self.listener.info(f"participant: {persona.name} — {persona.role}")

    def _open_sessions(self) -> None:
        for persona in self.personas:
            title = f"Roundtable · {one_line(self.topic, 60)} · {persona.name}"
            session_id = self.api.create_session(
                title=title,
                agent=self.participant_agent,
                model=self.model,
                location=self.location,
            )
            self.sessions[persona.name] = session_id
        self.listener.info(
            "sessions: " + ", ".join(f"{name}={sid}" for name, sid in self.sessions.items())
        )

    def _speaking_order(self, round_no: int) -> list[Persona]:
        shift = (round_no - 1) % len(self.personas)
        return self.personas[shift:] + self.personas[:shift]

    def _compose_turn_message(
        self,
        persona: Persona,
        round_no: int,
        increment: list[Entry],
        opening: bool,
        last_verdict: Verdict | None = None,
    ) -> str:
        instruction = prompts.turn_instruction(
            round_no, increment, opening=opening, last_verdict=last_verdict
        )
        if not opening:
            return instruction
        brief = prompts.participant_brief(persona, self.personas, self.topic)
        return f"{brief}\n\n---\n\n{instruction}"

    # -- moderation --------------------------------------------------------

    def _moderate(self, round_no: int) -> Verdict:
        try:
            raw = self.api.generate(
                prompts.moderator(self.topic, self.transcript_text(), round_no, self.max_rounds),
                self.moderator_model,
            )
        except RoundtableError as exc:
            self.listener.info(f"moderator check failed ({exc}); continuing")
            return Verdict("progressing", "moderator check unavailable")
        try:
            data = extract_json_object(raw)
            status = str(data.get("status") or "").strip().lower()
            reason = str(data.get("reason") or "").strip() or "no reason given"
            if status in VERDICT_STATUSES:
                return Verdict(status, reason)
        except ValueError:
            pass
        return self._verdict_from_prose(raw)

    @staticmethod
    def _verdict_from_prose(raw: str) -> Verdict:
        lowered = raw.lower()
        first_line = next((line.strip() for line in raw.splitlines() if line.strip()), "")
        reason = one_line(first_line or "moderator response could not be parsed", 200)
        for match in re.finditer(r"\b(concluded|stalled|progressing)\b", lowered):
            prefix = lowered[max(0, match.start() - 32) : match.start()]
            if _NEGATION_BEFORE.search(prefix):
                continue
            return Verdict(match.group(1), reason)
        return Verdict("progressing", reason)

    def _synthesise(self, stopped_because: str) -> str:
        outcome = {
            "concluded": "the participants converged on a conclusion",
            "stalled": "the discussion stalled without reaching full consensus",
            "max_rounds": "the round limit was reached before full consensus",
        }.get(stopped_because, "the discussion ended")
        self.listener.info("the moderator is writing the conclusion…")
        try:
            return self.api.generate(
                prompts.synthesis(
                    self.topic,
                    self.transcript_text(),
                    outcome,
                    self.verdicts,
                    self.rounds_held,
                ),
                self.moderator_model,
            )
        except RoundtableError as exc:
            raise RoundtableError(f"the moderator could not write the conclusion: {exc}") from exc

    # -- helpers -----------------------------------------------------------

    def transcript_text(self) -> str:
        if not self.entries:
            return "(no messages yet)"
        lines: list[str] = []
        current_round: int | None = None
        for entry in self.entries:
            if entry.round != current_round:
                current_round = entry.round
                lines.append(f"Round {entry.round}")
            lines.append(f"**{entry.persona.name}** ({entry.persona.role}): {entry.text}")
        return "\n".join(lines).strip()
