# roundtable

Run a **turn-based discussion between two to six OpenCode agents** on any topic.
A neutral moderator decides after each round whether the group has converged, and writes the
final answer. Every participant is a real OpenCode session, so you can open the TUI and read
exactly what each agent saw and said.

```bash
roundtable "Should a two-person startup use one monorepo or split internal tooling into its own repo?" --agents 3
```

This is the `roundtable` skill in [jp-skills](https://github.com/JP-matstat/jp-skills):
copy or symlink the `roundtable` skill folder into your agent's skills directory, or
symlink `bin/roundtable` onto your `PATH`.

The tool prints the discussion live, saves a markdown transcript, and ends with a conclusion:

```
Round 1

   Olof · founding product engineer
     I'd keep one monorepo, at least until something forces the split. ...

   Leif · platform security engineer
     Olof, I buy your velocity point on shared types, but ...

   moderator · round 1: progressing — there is still real disagreement about trust boundaries.

Round 2
   ...

   moderator · round 2: concluded — the participants converged on a concrete compromise.

Conclusion

**Conclusion:** The group converged on a hybrid ...
**Key points:** ...

cost: $0.000852 (participant sessions)
transcript: ./roundtable-20261018-212509-should-a-two-person-startup-use-one-monore.md
```

## Requirements

- **OpenCode 2.x** CLI on `PATH` (the tool talks to the running OpenCode service through
  `opencode api`; the CLI starts the service automatically if it is not running). If the binary
  lives elsewhere, set `ROUNDTABLE_OPENCODE=/path/to/opencode`.
- A **working model provider**. The default is `opencode-go/deepseek-v4.1-flash`; override it
  with `--model` or `ROUNDTABLE_MODEL`. See `roundtable --list-models`.
- **Python 3.10+** (standard library only — nothing to install).

## Usage

```bash
roundtable [TOPIC] [options]        # installed command (symlink to ./bin/roundtable)
./bin/roundtable [TOPIC] [options]  # from anywhere, without installing
python3 -m roundtable TOPIC ...     # from this directory (or with PYTHONPATH set)
```

Run it **bare** for a guided prompt — press Enter to accept the defaults:

```text
$ roundtable
Question: Should we switch to continuous replenishment?
Nr agents [3]: 4
Max rounds [6]: 8
```

`TOPIC` may be a question, a statement, or a whole brief. Use `-` to read it from stdin:

```bash
cat decision-brief.md | roundtable - --agents 5 --max-rounds 8
```

Supplying `--agents` / `--max-rounds` skips those prompts; passing the topic as an argument (or
piping it) skips the wizard entirely.

| Option | Default | Meaning |
| --- | --- | --- |
| `--agents N` | `3` | Number of participants, 2–6. Personas are generated from the topic. |
| `--max-rounds N` | `6` | Hard cap on rounds. The moderator normally stops earlier. |
| `--model PROVIDER/MODEL[#variant]` | `opencode-go/deepseek-v4.1-flash` | Model for participants. `ROUNDTABLE_MODEL` sets the default. |
| `--moderator-model ...` | same as `--model` | Model for the moderator and persona design. |
| `--turn-timeout SECONDS` | `600` | Per-turn limit; a hung turn is interrupted. |
| `--out PATH` | `./roundtable-<timestamp>-<slug>.md` | Transcript path. |
| `--no-transcript` | off | Do not write a transcript file. |
| `--quiet` | off | No live turn-by-turn output (still prints the conclusion). |
| `--json` | off | Suppress console output and print one JSON summary object to stdout. |
| `--no-color` | off | Disable ANSI colours (`NO_COLOR` is also respected). |
| `--list-models` | — | Print models available to this OpenCode project and exit. |

Exit codes: `0` success, `1` failure (a transcript with the error is still written), `130`
interrupted.

## How it works

1. **Persona design** — one one-shot generation turns the topic into `N` distinct roles with
   different priorities and a stated prior position (at least one skeptic). Participant names are
   fixed and assigned in order from **Olof, Leif, Sven, Knut, Hans, Hugo** — which is why the
   upper limit is 6 agents. If the model output cannot be parsed, the tool falls back to a built-in
   set of generic roles, so a run never dies on this step.
2. **One session per agent** — sessions are created in this directory's OpenCode project with the
   custom **`roundtable`** agent (see `opencode.json`): a tool-less, text-only participant.
3. **Rounds of turns** — agents speak in round-robin order, and the starting speaker rotates each
   round. An agent receives only what the *others* said since its last turn; its own earlier
   replies are already in its session history, so no tokens are wasted repeating them.
4. **Moderation** — after every full round a one-shot moderator call reads the transcript and
   answers `concluded`, `progressing`, or `stalled`.
5. **Synthesis** — the moderator writes the final deliverable: a direct conclusion, the strongest
   key points, and any open questions. "No consensus" is a valid outcome and is stated plainly.
6. **Transcript** — a markdown file with the metadata, participant list, full debate, moderator
   notes, conclusion, session ids, and the summed participant cost.

```
topic ──► persona design (one-shot)
              │
              ▼
        ┌─ session A ─┐
        ├─ session B ─┤  round-robin turns, one paragraph each
        ├─ session C ─┤  (agent only sees what others said since its last turn)
        └─ session D ─┘
              │  after each round
              ▼
        moderator verdict: concluded / progressing / stalled
              │  (or round cap)
              ▼
        synthesis ──► conclusion + transcript + session ids
```

Cost scales roughly with `agents × rounds`: each turn re-sends that agent's own session history
plus the new increment. With a small, fast model like the default, a 4-agent / 3-round discussion
costs a fraction of a cent.

## JSON output

`--json` suppresses the live console output and prints one JSON object to
stdout, for agents and scripts. It carries the topic, `conclusion`,
`raw_conclusion`, `key_points`, `open_questions`, `participants`,
`moderator_notes`, `rounds_held`, `stopped_because`, `model`,
`moderator_model`, `started_at`, `cost_usd` (with counted/total session
counts), `sessions`, `transcript` and `error`. Failures still exit non-zero and
emit the JSON object with the error included.

## Cost

At the end of every run the tool prints **one number**: the sum of the per-session cost OpenCode
reports for the participant sessions. The transcript records the same single total:

```
cost: $0.000852 (participant sessions)
```

Persona design and moderation are stateless one-shot calls (`/api/experimental/generate`), so
their cost is not tied to a session and is **not included** in the total ("participant sessions"
is the honest scope). With a small, fast model the whole discussion typically costs a fraction of
a cent.

## Sessions and inspection

Sessions belong to the OpenCode project rooted at **this directory** (the
`skills/roundtable` folder in a jp-skills checkout, or wherever the skill is
installed). To watch or audit a discussion, open the TUI there:

```bash
cd <roundtable directory> && opencode
```

Each session is titled `Roundtable · <topic> · <agent name>`. Sessions are **not deleted
automatically** — they are the audit trail. Delete them from the TUI, or with
`opencode api delete /api/session/<id>`. Transcripts list the ids.

## Configuration

`opencode.json` in this directory defines the participant agent:

```json
{
  "agents": {
    "roundtable": {
      "mode": "primary",
      "system": "You are a participant in a structured, turn-based roundtable discussion ...",
      "permissions": [{ "action": "*", "resource": "*", "effect": "deny" }]
    }
  }
}
```

- The permission rule denies every tool, so participants cannot read files, run shell commands,
  or ask questions — the discussion is pure reasoning.
- Edit `system` to change the shared behaviour of all participants. After editing, reload with
  `opencode api post /api/location/reload` (or restart the OpenCode service).
- The tool validates that the agent and the chosen model exist before spending any model calls,
  and fails with a clear message (including model suggestions) if they do not.

## Development

```bash
uv run pytest -q                       # unit tests, no network (fake API)
uv run ruff check .                    # lint
uv run --with mypy mypy roundtable/    # type check
```

Layout:

```
opencode.json              # the tool-less "roundtable" participant agent
bin/roundtable             # launcher (stdlib only)
roundtable/
├── cli.py                 # argparse, wiring, transcript saving
├── opencode_api.py        # `opencode api` wrapper + ModelRef
├── orchestrator.py        # persona design, rounds, moderation, synthesis
├── prompts.py             # all prompt templates
├── render.py              # console output + markdown transcript
└── errors.py
tests/                     # unit tests using a FakeAPI
```

The tests drive `Discussion` against a fake API object, so the loop logic (turn increments,
rotation, stopping rules, fallbacks) is tested without spending tokens. Only the API wrapper and
the real prompts touch a live OpenCode service.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `model ... is not available` | `roundtable --list-models`; check the provider is configured/authenticated in OpenCode. |
| `agent 'roundtable' is not defined` | `opencode.json` is missing or the service has not reloaded it: `opencode api post /api/location/reload`. |
| `model error: ... API key ... expired` | Refresh that provider's credentials in OpenCode (or pick another `--model`). |
| `cannot reach the OpenCode service` | `opencode service status`; the CLI normally starts the service itself. |
| A turn hangs | It is interrupted after `--turn-timeout` seconds; raise the limit for slow models. |
| Transcript not written | Check write permission on the target directory, or pass `--out`. |
