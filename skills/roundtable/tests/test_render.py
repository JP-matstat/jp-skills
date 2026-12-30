"""Tests for small helpers: model refs, slugs, transcript paths, markdown."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from roundtable.opencode_api import ModelRef
from roundtable.orchestrator import DiscussionResult, Entry, Persona, Usage, Verdict
from roundtable.render import (
    default_transcript_path,
    format_cost,
    slugify,
    transcript_markdown,
)


def test_model_ref_parse_plain() -> None:
    model = ModelRef.parse("opencode-go/deepseek-v4.1-flash")
    assert model.provider == "opencode-go"
    assert model.model == "deepseek-v4.1-flash"
    assert model.variant is None
    assert str(model) == "opencode-go/deepseek-v4.1-flash"
    assert model.payload() == {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"}


def test_model_ref_parse_variant() -> None:
    model = ModelRef.parse("opencode-go/deepseek-v4.1-flash#high")
    assert model.variant == "high"
    assert model.payload()["variant"] == "high"
    assert str(model) == "opencode-go/deepseek-v4.1-flash#high"


@pytest.mark.parametrize("spec", ["no-slash", "/model", "provider/", ""])
def test_model_ref_rejects_invalid(spec: str) -> None:
    with pytest.raises(ValueError):
        ModelRef.parse(spec)


def test_slugify() -> None:
    assert slugify("Should we switch to continuous replenishment?") == (
        "should-we-switch-to-continuous-replenishment"
    )
    assert slugify("  ???  ") == "discussion"
    assert len(slugify("x" * 200, limit=20)) <= 20


def test_default_transcript_path(tmp_path: Path) -> None:
    when = datetime(2026, 10, 18, 21, 5, 9, tzinfo=timezone.utc)
    path = default_transcript_path(tmp_path, "Hello, world!", when)
    assert path == tmp_path / "roundtable-20261018-210509-hello-world.md"


def sample_result(**overrides) -> DiscussionResult:
    personas = [
        Persona("Olof", "systems engineer", "prefers simple systems."),
        Persona("Leif", "skeptic", "distrusts untested plans."),
    ]
    entries = [
        Entry(1, personas[0], "First line.\n\nSecond paragraph."),
        Entry(1, personas[1], "I disagree."),
        Entry(2, personas[1], "Fine, I concede."),
    ]
    values = {
        "topic": "Is batching better?",
        "personas": personas,
        "entries": entries,
        "verdicts": [Verdict("progressing", "still going"), Verdict("concluded", "agreement")],
        "conclusion": "**Conclusion:** yes-ish.",
        "sessions": {"Olof": "ses_1", "Leif": "ses_2"},
        "rounds_held": 2,
        "max_rounds": 4,
        "stopped_because": "concluded",
        "model": "test/model",
        "moderator_model": "test/model",
        "location": "/tmp/roundtable",
        "started_at": datetime(2026, 10, 18, 21, 0, tzinfo=timezone.utc),
        "usage": Usage(cost_usd=0.002345, sessions_counted=2, sessions_total=2),
    }
    values.update(overrides)
    return DiscussionResult(**values)


def test_transcript_markdown_contains_everything() -> None:
    text = transcript_markdown(sample_result())
    assert text.startswith("# Roundtable — Is batching better?")
    assert "> Is batching better?" in text
    assert "- **Started:** 2026-10-18 21:00 UTC" in text
    assert "**Cost:** $0.002345 (participant sessions; moderator calls not metered)" in text
    assert text.count("$0.002345") == 1
    assert "## Participants" in text
    assert "**Olof** — systems engineer" in text
    assert "### Round 1" in text and "### Round 2" in text
    assert "> First line." in text
    assert "## Moderator notes" in text
    assert "`concluded` — agreement" in text
    assert "## Conclusion" in text
    assert "**Conclusion:** yes-ish." in text
    assert "`ses_1`" in text
    assert "0.001000" not in text


def test_format_cost() -> None:
    assert format_cost(0) == "$0.00"
    assert format_cost(0.0001234) == "$0.000123"
    assert format_cost(0.42) == "$0.4200"


def test_transcript_markdown_records_errors() -> None:
    text = transcript_markdown(sample_result(conclusion=""), error="boom")
    assert "## Error" in text
    assert "> boom" in text
    assert "_No conclusion was produced._" in text
