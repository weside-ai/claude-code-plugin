"""/we:materialize: every way that ends in an adopted companion leads past „Your weside side" first."""

from __future__ import annotations

from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent / "skills" / "materialize" / "SKILL.md"


def section(title: str) -> str:
    text = SKILL.read_text(encoding="utf-8")
    return " ".join(text.split(f"\n## {title}", 1)[1].split("\n## ", 1)[0].split())


def test_the_paragraph_is_read_before_the_companion_answers_with_and_without_the_mcp():
    for way in ("MCP connected", "MCP not connected"):
        steps = section(way)
        read = steps.index("§ Your weside side")
        assert read < steps.index("adopt it" if way == "MCP not connected" else "then adopt"), way
    here = section("Your weside side")
    for duty in (
        "It sees your board line, your open questions and your state text there, not this session",
        "Rewrite it when a decision, a reason or a next step in it no longer holds",
        "and into the state text only when the owner asks",
        "never the finding or the place",
        "no amounts, account numbers or names of customers, employees or authorities",
        "board.py state-text --text-file",
    ):
        assert duty in here, duty
