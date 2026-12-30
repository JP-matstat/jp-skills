"""Tests for the discussion orchestrator (no network, fake API)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from roundtable.errors import ApiError, RoundtableError
from roundtable.opencode_api import ModelRef
from roundtable.orchestrator import (
    PARTICIPANT_NAMES,
    Discussion,
    NullListener,
    Persona,
    extract_json_array,
    extract_json_object,
    fallback_personas,
)

MODEL = ModelRef("test", "model")
LOCATION = Path("/tmp/roundtable-tests")
PERSONAS = [
    Persona("Olof", "systems engineer", "prefers proven, simple systems."),
    Persona("Leif", "skeptic", "suspects every plan until tested."),
    Persona("Sven", "operations lead", "cares about cost and uptime."),
]
DEFAULT_PERSONA_PAYLOAD = [
    {"role": "systems engineer", "stance": "prefers proven, simple systems."},
    {"role": "skeptic", "stance": "suspects every plan until tested."},
    {"role": "operations lead", "stance": "cares about cost and uptime."},
]


class FakeAPI:
    """Implements just the OpencodeAPI surface the orchestrator uses."""

    def __init__(
        self,
        *,
        personas_payload: list[dict] | None = None,
        verdicts: list[str] | None = None,
        conclusion: str = "Final answer.",
        persona_reply: str | None = None,
        verdict_reply: str | None = None,
        models: list[dict] | None = None,
        agents: list[dict] | None = None,
    ) -> None:
        self.personas_payload = (
            DEFAULT_PERSONA_PAYLOAD if personas_payload is None else personas_payload
        )
        self.verdicts = list(verdicts or ["progressing"] * 20)
        self.conclusion = conclusion
        self.persona_reply = persona_reply
        self.verdict_reply = verdict_reply
        self.models_data = (
            models if models is not None else [{"providerID": "test", "id": "model", "enabled": True}]
        )
        self.agents_data = agents if agents is not None else [{"id": "roundtable"}]
        self.sessions: list[dict] = []
        self.prompts: dict[str, list[str]] = {}
        self.generate_prompts: list[str] = []
        self.usage_failures: set[str] = set()
        self._turn = 0

    def server_info(self) -> dict:
        return {"version": "test"}

    def agents(self, location: Path) -> list[dict]:
        return self.agents_data

    def models(self, location: Path) -> list[dict]:
        return self.models_data

    def create_session(self, *, title: str, agent: str, model: ModelRef, location: Path) -> str:
        session_id = f"ses_{len(self.sessions)}"
        self.sessions.append(
            {
                "id": session_id,
                "title": title,
                "agent": agent,
                "model": str(model),
                "location": str(location),
            }
        )
        return session_id

    def take_turn(self, session_id: str, text: str, timeout: float) -> str:
        self.prompts.setdefault(session_id, []).append(text)
        self._turn += 1
        return f"reply-{self._turn}"

    def session_cost(self, session_id: str) -> float:
        if session_id in self.usage_failures:
            raise ApiError("usage unavailable")
        return 0.001

    def generate(self, prompt: str, model: ModelRef, timeout: float | None = None) -> str:
        self.generate_prompts.append(prompt)
        if "Design its participants" in prompt:
            if self.persona_reply is not None:
                return self.persona_reply
            return json.dumps(self.personas_payload)
        if "Judge the state of the discussion" in prompt:
            if self.verdict_reply is not None:
                return self.verdict_reply
            status = self.verdicts.pop(0) if self.verdicts else "progressing"
            return json.dumps({"status": status, "reason": f"{status} reason"})
        if "Write the final deliverable" in prompt:
            return self.conclusion
        raise AssertionError(f"unexpected generate prompt: {prompt[:120]!r}")


def make_discussion(api: FakeAPI, **kwargs) -> Discussion:
    defaults = {
        "topic": "Should we switch to continuous replenishment?",
        "model": MODEL,
        "location": LOCATION,
        "agents": 3,
        "max_rounds": 5,
        "listener": NullListener(),
    }
    defaults.update(kwargs)
    return Discussion(api, **defaults)


def test_concludes_after_first_round() -> None:
    api = FakeAPI(verdicts=["concluded"])
    result = make_discussion(api).run()

    assert result.rounds_held == 1
    assert [entry.persona.name for entry in result.entries] == ["Olof", "Leif", "Sven"]
    assert result.stopped_because == "concluded"
    assert result.conclusion == "Final answer."
    assert len(api.sessions) == 3
    assert {session["agent"] for session in api.sessions} == {"roundtable"}
    assert {session["model"] for session in api.sessions} == {"test/model"}
    assert {session["location"] for session in api.sessions} == {str(LOCATION)}


def test_turn_increments_and_round_rotation() -> None:
    api = FakeAPI(verdicts=["progressing", "concluded"])
    result = make_discussion(api).run()

    assert result.rounds_held == 2
    assert len(result.entries) == 6

    ada = api.prompts["ses_0"]
    assert len(ada) == 2
    assert "You are the first to speak" in ada[0]
    assert "House rules" in ada[0]
    assert "reply-" not in ada[0]
    # Olof speaks last in round 2, after the round rotation: he sees everything
    # the others said since her own last turn, but never her own reply.
    assert "House rules" not in ada[1]
    for expected in ("reply-2", "reply-3", "reply-4", "reply-5"):
        assert expected in ada[1]
    assert "reply-1" not in ada[1]

    bo = api.prompts["ses_1"]
    assert "reply-1" in bo[0]  # opening turn, sees Olof
    # Leif opens round 2 (rotation) and only saw Sven's round-1 reply since his own turn.
    assert "Round 2" in bo[1]
    assert "reply-3" in bo[1]
    assert "reply-1" not in bo[1]

    cy = api.prompts["ses_2"]
    assert "reply-1" in cy[0] and "reply-2" in cy[0]
    assert "reply-4" in cy[1]
    assert "reply-2" not in cy[1]


def test_max_rounds_cap() -> None:
    api = FakeAPI(verdicts=["progressing"] * 10)
    result = make_discussion(api, max_rounds=2).run()

    assert result.rounds_held == 2
    assert result.stopped_because == "max_rounds"
    assert len(result.entries) == 6
    moderator_calls = sum("Judge the state" in p for p in api.generate_prompts)
    synthesis_calls = sum("Write the final deliverable" in p for p in api.generate_prompts)
    assert (moderator_calls, synthesis_calls) == (2, 1)


def test_stalled_stops_the_discussion() -> None:
    api = FakeAPI(verdicts=["stalled"])
    result = make_discussion(api).run()

    assert result.rounds_held == 1
    assert result.stopped_because == "stalled"
    assert result.verdicts[0].status == "stalled"


def test_broken_persona_design_falls_back() -> None:
    api = FakeAPI(persona_reply="Sure! Here are some personas: totally not JSON", verdicts=["concluded"])
    result = make_discussion(api).run()

    assert [persona.name for persona in result.personas] == ["Olof", "Leif", "Sven"]
    assert len(result.entries) == 3


def test_persona_names_come_from_fixed_list() -> None:
    payload = [
        {"name": "Nadia", "role": "engineer", "stance": "a"},
        {"name": "Omar", "role": "skeptic", "stance": "b"},
        {"name": "Ivo", "role": "operator", "stance": "c"},
    ]
    api = FakeAPI(personas_payload=payload, verdicts=["concluded"])
    result = make_discussion(api).run()

    assert [persona.name for persona in result.personas] == ["Olof", "Leif", "Sven"]


def test_unparseable_verdict_falls_back_to_prose() -> None:
    api = FakeAPI(verdict_reply="My assessment: the discussion has stalled.")
    result = make_discussion(api).run()

    assert result.verdicts[0].status == "stalled"
    assert result.stopped_because == "stalled"


def test_negated_concluded_prose_is_not_treated_as_concluded() -> None:
    assert Discussion._verdict_from_prose("The group has not concluded yet.").status == (
        "progressing"
    )
    api = FakeAPI(verdict_reply="My assessment: the group has not concluded yet.")
    result = make_discussion(api, max_rounds=1).run()
    assert result.verdicts[0].status == "progressing"
    assert result.stopped_because == "max_rounds"


def test_moderator_verdict_is_passed_to_next_round_and_synthesis() -> None:
    api = FakeAPI(verdicts=["progressing", "concluded"])
    result = make_discussion(api).run()

    assert result.rounds_held == 2
    for prompts in api.prompts.values():
        assert len(prompts) == 2
        assert "Moderator's note after round 1: progressing — progressing reason" in prompts[1]
    assert "Moderator's note" not in api.prompts["ses_0"][0]
    synthesis_prompt = next(p for p in api.generate_prompts if "Write the final deliverable" in p)
    assert "Round 1 — progressing — progressing reason" in synthesis_prompt
    assert "Round 2 — concluded — concluded reason" in synthesis_prompt


def test_unknown_model_is_rejected_before_any_session() -> None:
    api = FakeAPI(models=[{"providerID": "other", "id": "different", "enabled": True}])
    with pytest.raises(RoundtableError, match="not available"):
        make_discussion(api).run()
    assert api.sessions == []


def test_missing_agent_is_rejected_before_any_session(monkeypatch) -> None:
    monkeypatch.setattr("roundtable.orchestrator.LOCATION_BOOT_TIMEOUT", 0.05)
    monkeypatch.setattr("roundtable.orchestrator.time.sleep", lambda seconds: None)
    api = FakeAPI(agents=[{"id": "build"}])
    with pytest.raises(RoundtableError, match="not defined"):
        make_discussion(api).run()
    assert api.sessions == []


def test_explicit_personas_skip_design_call() -> None:
    api = FakeAPI(verdicts=["concluded"])
    result = make_discussion(api, personas=PERSONAS).run()

    assert result.personas == PERSONAS
    assert not any("Design its participants" in prompt for prompt in api.generate_prompts)


def test_too_many_agents_rejected() -> None:
    api = FakeAPI()
    with pytest.raises(ValueError, match="between 2 and 6"):
        make_discussion(api, agents=7)


def test_fallback_personas_use_fixed_names() -> None:
    personas = fallback_personas(6)
    assert [persona.name for persona in personas] == list(PARTICIPANT_NAMES)


class ColdStartAPI(FakeAPI):
    """The first agent listing races the location boot and misses the custom agent."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.agent_calls = 0

    def agents(self, location: Path) -> list[dict]:
        self.agent_calls += 1
        if self.agent_calls == 1:
            return [{"id": "build"}]
        return [{"id": "roundtable"}]


def test_waits_for_cold_location_config(monkeypatch) -> None:
    monkeypatch.setattr("roundtable.orchestrator.time.sleep", lambda seconds: None)
    api = ColdStartAPI(verdicts=["concluded"])
    result = make_discussion(api).run()

    assert api.agent_calls >= 2
    assert result.stopped_because == "concluded"


def test_usage_is_summed_across_participant_sessions() -> None:
    api = FakeAPI(verdicts=["concluded"])
    result = make_discussion(api).run()

    assert result.usage.sessions_total == 3
    assert result.usage.sessions_counted == 3
    assert result.usage.cost_usd == pytest.approx(0.003)


def test_usage_failure_for_one_session_is_tolerated() -> None:
    api = FakeAPI(verdicts=["concluded"])
    api.usage_failures = {"ses_1"}
    result = make_discussion(api).run()

    assert result.usage.sessions_total == 3
    assert result.usage.sessions_counted == 2
    assert result.usage.cost_usd == pytest.approx(0.002)


def test_extract_json_helpers() -> None:
    assert extract_json_array('```json\n[{"a": 1}]\n```') == [{"a": 1}]
    assert extract_json_object('Sure: {"status": "concluded"} — done') == {"status": "concluded"}
    with pytest.raises(ValueError):
        extract_json_array("no array here")
    with pytest.raises(ValueError):
        extract_json_object("[1, 2, 3]")
