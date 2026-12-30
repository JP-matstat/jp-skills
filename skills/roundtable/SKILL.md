---
name: roundtable
description: >
  Run a moderated, turn-based discussion between two to six OpenCode agents
  on a question or decision brief, ending in a written conclusion and a
  markdown transcript. Use when the user asks for a roundtable discussion or
  invokes /roundtable.
---

# Roundtable

A roundtable puts two to six OpenCode agents in a structured discussion and
has a neutral moderator decide when the group has converged. Every participant
is a real OpenCode session, so the discussion can be audited afterward in the
OpenCode TUI.

Run the tool from this skill's directory; do not reimplement its loop.

```bash
<this skill's directory>/bin/roundtable "Should we split this service into its own repo?" --agents 4 --max-rounds 6
```

The topic can be a question, a statement, or a whole brief. Read it from stdin
with `-`, or run without a topic for the interactive prompt:

```bash
cat decision-brief.md | <this skill's directory>/bin/roundtable - --agents 5
```

## Useful options

| Option | Default | Meaning |
| --- | --- | --- |
| `--agents N` | `3` | Participants, 2–6; personas are generated from the topic |
| `--max-rounds N` | `6` | Hard cap; the moderator usually stops earlier |
| `--model PROVIDER/MODEL[#variant]` | `opencode-go/deepseek-v4.1-flash` | Participant model |
| `--moderator-model ...` | same as `--model` | Moderator and persona-design model |
| `--turn-timeout SECONDS` | `600` | Per-turn limit |
| `--out PATH` | `./roundtable-<timestamp>-<slug>.md` | Transcript path |
| `--no-transcript` | off | Do not write a transcript |
| `--quiet` | off | No live turn-by-turn output |
| `--list-models` | — | List available models and exit |

## Requirements and failure modes

- **OpenCode 2.x** on `PATH` (or set `ROUNDTABLE_OPENCODE`). The tool talks to
  the running OpenCode service through `opencode api`.
- A working model provider; check with `--list-models` if a model is rejected.
- Python 3.10+; standard library only.

The tool validates the `roundtable` agent and the chosen models before any
model call. `opencode.json` in this directory defines the tool-less participant
agent. If the agent is missing, reload the OpenCode location with
`opencode api post /api/location/reload`.

## What to report back

The tool prints each round live and ends with a conclusion, key points, open
questions, total participant-session cost, and the transcript path. Report the
conclusion to the user, mention the transcript path, and include the session
ids if they asked for an audit trail. "No consensus" is a valid outcome.

Sessions stay in OpenCode as the audit trail; do not delete them unless asked.
Generated `roundtable-*.md` transcripts may contain the user's topic and should
not be committed to a repository unless the user wants to keep them.

## Development

```bash
cd <this skill's directory>
uv run pytest -q
uv run ruff check .
uv run --with mypy mypy roundtable/
```
