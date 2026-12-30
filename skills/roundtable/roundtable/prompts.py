"""Prompt templates used by the roundtable facilitator/moderator."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .orchestrator import Entry, Persona, Verdict


def persona_design(topic: str, count: int) -> str:
    return f"""You are the facilitator of a roundtable discussion. Design its participants.

TOPIC UNDER DISCUSSION:
\"\"\"
{topic}
\"\"\"

Design exactly {count} participants with genuinely different perspectives, priorities and expertise, chosen to surface the real tensions in this topic. At least one participant must be a sharp skeptic of the most obvious or default position.

Return ONLY a JSON array (no markdown fences, no commentary) with exactly {count} objects shaped like:
[{{"role": "lab automation engineer", "stance": "one sentence on their priors and what they care most about"}}]

Rules: role is 2-6 words; stance is one sentence. Write in the same language as the topic. Do not include names — the facilitator assigns fixed names."""


def participant_brief(persona: Persona, personas: list[Persona], topic: str) -> str:
    others = "\n".join(f"- {other.name} — {other.role}" for other in personas if other is not persona)
    return f"""You are **{persona.name}**, {persona.role}. Your point of view: {persona.stance}

You are one of {len(personas)} participants in a moderated, turn-based roundtable discussion. The other participants are:
{others}

TOPIC UNDER DISCUSSION:
\"\"\"
{topic}
\"\"\"

House rules:
1. The facilitator decides who speaks and relays what the others said. Speak only as yourself, and only when called on.
2. Keep each turn to one short paragraph (roughly 180 words at most). Be concrete and substantive; no filler.
3. Engage with what others actually said — use their names. Challenge weak reasoning; build on strong points.
4. Disagreement is valuable. Do not converge just to be agreeable; change your position only when persuaded by an argument or evidence.
5. This is pure reasoning and conversation. You have no tools, no file access and no web. Never attempt to use a tool."""


TURN_INSTRUCTIONS = (
    "Respond to the current state of the discussion: agree, challenge, refine or build. "
    "Keep it to one paragraph. If you believe the group has genuinely converged, say so and "
    "state the conclusion you would endorse."
)


def turn_instruction(
    round_no: int,
    increment: Iterable[Entry],
    *,
    opening: bool,
    last_verdict: Verdict | None = None,
) -> str:
    history = "\n\n".join(
        f"**{entry.persona.name}** ({entry.persona.role}): {entry.text}" for entry in increment
    )
    if opening and not history:
        return (
            f"Round {round_no}. You are the first to speak. State your opening position on the "
            "topic — your main claim and the strongest reason for it — and stop there. Do not try "
            "to summarise the others."
        )
    if opening:
        preamble = "Before you speak, here is what the table has said so far:"
    else:
        preamble = f"Round {round_no}. Since your last turn, this is what the others said:"
    note = ""
    if last_verdict is not None:
        note = (
            f"\n\nModerator's note after round {round_no - 1}: "
            f"{last_verdict.status} — {last_verdict.reason}"
        )
    return f"{preamble}\n\n{history}{note}\n\nYour turn. {TURN_INSTRUCTIONS}"


def moderator(topic: str, transcript: str, round_no: int, max_rounds: int) -> str:
    return f"""You are the neutral moderator of the roundtable below. Judge the state of the discussion; you do not take sides.

TOPIC UNDER DISCUSSION:
\"\"\"
{topic}
\"\"\"

TRANSCRIPT SO FAR (round by round):
{transcript}

Round {round_no} of at most {max_rounds} has just finished.

Respond with ONLY a JSON object:
{{"status": "concluded" | "progressing" | "stalled", "reason": "one sentence"}}

- "concluded": the participants have effectively converged on a definite answer or conclusion.
- "progressing": there is still real, productive disagreement; another round has a good chance of improving the outcome.
- "stalled": the last rounds repeat the same points without moving; more rounds will not help."""


def synthesis(
    topic: str,
    transcript: str,
    outcome: str,
    verdicts: Iterable[Verdict],
    rounds_held: int,
) -> str:
    notes = "\n".join(
        f"- Round {index} — {verdict.status} — {verdict.reason}"
        for index, verdict in enumerate(verdicts, start=1)
    ) or "(no moderator notes)"
    return f"""You are the neutral moderator. The roundtable below has finished after {rounds_held} round(s); {outcome}.

TOPIC UNDER DISCUSSION:
\"\"\"
{topic}
\"\"\"

TRANSCRIPT:
{transcript}

MODERATOR NOTES:
{notes}

Write the final deliverable for the person who posed the topic, in markdown, structured exactly like this:

**Conclusion:** 2-4 sentences giving the group's answer. If the group did not reach consensus, say so plainly, state the competing positions and which one the discussion supported best.
**Key points:** 3-6 bullets with the strongest arguments and considerations that emerged.
**Open questions:** 0-3 bullets with what remains unresolved; omit this section if nothing remains.

Do not add commentary before or after. No "Here is". Be concise and specific."""
