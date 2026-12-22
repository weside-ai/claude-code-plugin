#!/usr/bin/env python3
"""Red arms for check-instruction-budget.py: one fixture per check that must fail, with
the message asserted, plus a clean fixture that must exit 0.

Run with: python3 -m pytest -q we/scripts/test_check_instruction_budget.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check-instruction-budget.py")

try:
    import yaml  # noqa: F401

    HAS_YAML = True
except ImportError:
    HAS_YAML = False


def lines(n: int, prefix: str = "line") -> str:
    return "".join(f"{prefix} {i}\n" for i in range(n))


class GateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.write("src/app.py", "print('hi')\n")
        self.write("AGENTS.md", "# Repo\n\nShort.\n")

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_gate(self) -> tuple[int, str]:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root)],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.returncode, result.stdout

    def assert_red(self, check: str, fragment: str) -> None:
        code, out = self.run_gate()
        self.assertEqual(code, 1, out)
        self.assertIn(f"[{check}]", out)
        self.assertIn(fragment, out)

    def test_clean_fixture_passes(self):
        self.write(".claude/rules/py.md", '---\npaths:\n  - "src/**/*.{py,pyi}"\n---\n# Py\n')
        self.write(".claude/rules/always.md", "# Always\n\nOne rule.\n")
        self.write(
            ".claude/skills/demo/SKILL.md",
            '---\nname: demo\ndescription: Does a demo. Triggers: "demo".\n---\n'
            "Read [the guide](references/guide.md).\n",
        )
        self.write(".claude/skills/demo/references/guide.md", "# Guide\n" + lines(20))
        self.write(
            ".claude/agents/helper.md", "---\nname: helper\ndescription: Helps.\n---\nBody\n"
        )
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)
        self.assertIn("0 error(s)", out)

    def test_unconditional_rule_over_200_lines(self):
        self.write(".claude/rules/big.md", "# Big\n" + lines(205))
        self.assert_red("rule-lines", "206 lines, unconditional rule max 200")

    def test_unconditional_rules_total_over_budget(self):
        for name in ("a", "b", "c", "d"):
            self.write(f".claude/rules/{name}.md", lines(160))
        self.assert_red("rules-total", "unconditional rules total 640 lines > budget 600")

    def test_budget_override_from_config(self):
        self.write(".claude/rules/mid.md", lines(150))
        self.write(
            ".weside/config.json", json.dumps({"optimization": {"budget": {"rule_lines": 100}}})
        )
        self.assert_red("rule-lines", "150 lines, unconditional rule max 100")

    def test_instruction_file_over_200_lines(self):
        self.write("AGENTS.md", lines(201))
        self.assert_red("instruction-file-lines", "AGENTS.md: 201 lines > 200")

    def test_globs_key_is_flagged(self):
        self.write(".claude/rules/g.md", '---\nglobs: "src/**"\n---\n# G\n')
        self.assert_red("rule-globs", "`globs:` is ignored by Claude Code")

    @unittest.skipUnless(HAS_YAML, "PyYAML not installed")
    def test_rule_with_unfixable_yaml_is_an_error(self):
        # probe fixture `unfixable-yaml-unrelated`: quoting cannot repair a list item
        self.write(".claude/rules/y.md", '---\npaths:\n  - "src/**"\n  - *.md\n---\n# Y\n')
        self.assert_red("rule-yaml", "the rule always loads")

    def test_opening_fence_with_trailing_space_is_valid_frontmatter(self):
        self.write("src/a.py", "x\n")
        self.write(".claude/rules/t.md", '--- \npaths:\n  - "src/**"\n---\n# T\n')
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)
        self.assertNotIn("None", out)

    @unittest.skipUnless(HAS_YAML, "PyYAML not installed")
    def test_rule_with_quotable_yaml_is_a_warning(self):
        # probe fixture `colon-value-scoped`: Claude Code quotes the value and the rule still scopes
        self.write("src/a.py", "x\n")
        self.write(
            ".claude/rules/y.md", '---\ndescription: a: b\npaths:\n  - "src/**"\n---\n# Y\n'
        )
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)
        self.assertIn("Claude Code quotes the values and retries", out)

    @unittest.skipUnless(HAS_YAML, "PyYAML not installed")
    def test_rule_with_unfixable_yaml_counts_as_unconditional(self):
        self.write(".claude/rules/y.md", "---\npaths:\n  - *.md\n---\n" + lines(205))
        self.assert_red("rule-lines", "unconditional rule max 200")

    def test_pointer_match_is_path_anchored(self):
        self.write(".claude/rules/core/x.md", '---\npaths:\n  - "src/**"\n---\n' + lines(120))
        self.write("AGENTS.md", "# Repo\n\nSee `docs/core/x.md`.\n")
        self.write(".claude/rules/core/y.md", "# Y\n\nThis rule is `core/x.md`'s sibling.\n")
        code, out = self.run_gate()
        self.assertIn("[contents-missing]", out)  # y.md names core/x.md bare: a pointer
        self.write(".claude/rules/core/y.md", "# Y\n")
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)  # docs/core/x.md is not core/x.md

    def test_a_rule_naming_itself_is_no_pointer(self):
        self.write(
            ".claude/rules/self.md",
            '---\npaths:\n  - "src/**"\n---\n# Self (`self.md`)\n' + lines(120),
        )
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)

    def test_default_root_is_the_git_toplevel(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.write("AGENTS.md", lines(201))
        (self.root / "src").mkdir(exist_ok=True)
        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=self.root / "src",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("AGENTS.md: 201 lines > 200", result.stdout)

    def test_rule_with_unclosed_frontmatter_is_an_error(self):
        self.write(".claude/rules/u.md", '---\npaths:\n  - "src/**"\n# U\n')
        self.assert_red("rule-yaml", "unterminated frontmatter")

    @unittest.skipUnless(HAS_YAML, "PyYAML not installed")
    def test_skill_with_lenient_yaml_is_only_a_warning(self):
        self.write(
            ".claude/skills/s/SKILL.md",
            '---\nname: s\ndescription: Does s. Triggers: "s".\n---\nBody\n',
        )
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)
        self.assertIn("[skill-yaml]", out)
        self.assertIn("still loads it", out)

    def test_paths_glob_matching_nothing(self):
        self.write(".claude/rules/dead.md", '---\npaths:\n  - "lib/**/*.rb"\n---\n# Dead\n')
        self.assert_red("rule-paths-unmatched", "the rule never loads")

    def test_one_dead_glob_among_live_ones_is_a_warning(self):
        self.write(
            ".claude/rules/mixed.md",
            '---\npaths:\n  - "src/**/*.py"\n  - "lib/**/*.rb"\n---\n# Mixed\n',
        )
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)
        self.assertIn("`paths:` glob matches no file: lib/**/*.rb", out)

    def test_brace_expansion_is_not_flagged(self):
        self.write(".claude/rules/b.md", '---\npaths: "src/*.{py,ts}"\n---\n# B\n')
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)
        self.assertNotIn("rule-paths-unmatched", out)

    def test_pointer_target_rule_without_contents(self):
        self.write(".claude/rules/long.md", '---\npaths:\n  - "src/**"\n---\n' + lines(120))
        self.write("AGENTS.md", "# Repo\n\nDetail: `.claude/rules/long.md`.\n")
        self.assert_red("contents-missing", "pointed at by another instruction file")

    def test_pointer_target_with_contents_passes(self):
        self.write(
            ".claude/rules/long.md",
            '---\npaths:\n  - "src/**"\n---\n# Long\n\n## Contents\n\nA · B\n' + lines(120),
        )
        self.write("AGENTS.md", "# Repo\n\nDetail: `.claude/rules/long.md`.\n")
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)

    def test_skill_over_500_lines(self):
        self.write(
            ".claude/skills/s/SKILL.md", "---\nname: s\ndescription: S.\n---\n" + lines(500)
        )
        self.assert_red("skill-lines", "504 lines > 500")

    def test_skill_listing_over_1536_chars(self):
        desc = "x" * 1500
        self.write(
            ".claude/skills/s/SKILL.md",
            f"---\nname: s\ndescription: {desc}\nwhen_to_use: {'y' * 40}\n---\nBody\n",
        )
        self.assert_red("skill-listing", "description + when_to_use 1540 chars > 1536")

    def test_path_scoped_rule_over_40000_chars(self):
        self.write(".claude/rules/big.md", '---\npaths:\n  - "src/**"\n---\n' + "x" * 40001 + "\n")
        self.assert_red("rule-char-cap", "40030 chars > 40000")

    def test_path_scoped_rule_over_32000_chars_only_warns(self):
        self.write(".claude/rules/big.md", '---\npaths:\n  - "src/**"\n---\n' + "x" * 32001 + "\n")
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)
        self.assertIn("32030 chars > 32000, the cut is at 40000 [rule-char-cap]", out)

    def test_angle_bracket_in_skill_description(self):
        self.write(
            ".claude/skills/s/SKILL.md",
            "---\nname: s\ndescription: >\n  Writes docs/plans/<vision>/PRD.md.\n---\nBody\n",
        )
        self.assert_red("skill-description-angle-bracket", "`<` or `>` in `description`")

    def test_angle_bracket_in_when_to_use(self):
        self.write(
            ".claude/skills/s/SKILL.md",
            "---\nname: s\ndescription: S.\nwhen_to_use: a -> b\n---\nBody\n",
        )
        self.assert_red("skill-description-angle-bracket", "`<` or `>` in `when_to_use`")

    def test_skill_reference_over_100_lines_without_contents(self):
        self.write(
            ".claude/skills/s/SKILL.md",
            "---\nname: s\ndescription: S.\n---\nSee `references/big.md`.\n",
        )
        self.write(".claude/skills/s/references/big.md", lines(101))
        self.assert_red("contents-missing", "101 lines, read by .claude/skills/s/SKILL.md")

    def test_skill_reference_two_levels_deep(self):
        self.write(
            ".claude/skills/s/SKILL.md",
            "---\nname: s\ndescription: S.\n---\nSee [a](a.md).\n",
        )
        self.write(".claude/skills/s/a.md", "See [b](b.md).\n")
        self.write(".claude/skills/s/b.md", "Deep.\n")
        self.assert_red("skill-nested-ref", "reached only through .claude/skills/s/a.md")

    def test_agent_without_description(self):
        self.write(".claude/agents/x.md", "---\nname: x\n---\nBody\n")
        self.assert_red("agent-frontmatter", "needs `name` and `description`")

    def test_combined_agent_descriptions_over_budget(self):
        for i in range(5):
            self.write(
                f".claude/agents/a{i}.md", f"---\nname: a{i}\ndescription: {'w' * 13000}\n---\n"
            )
        self.assert_red("agent-descriptions", "tokens > 15000")

    def test_configured_exclude_skips_a_tree(self):
        self.write(
            "content/skills/x/SKILL.md", "---\nname: x\ndescription: X.\n---\n" + lines(600)
        )
        self.assert_red("skill-lines", "content/skills/x/SKILL.md")
        self.write(".weside/config.json", json.dumps({"optimization": {"exclude": ["content"]}}))
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)

    def ref_warnings(self) -> list[str]:
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)
        return [line for line in out.splitlines() if "[ref-path-missing]" in line]

    def test_a_deleted_path_in_a_rule_warns_with_file_and_line(self):
        self.write("apps/api/app/crud/user.py", "x = 1\n")
        self.write(
            ".claude/rules/r.md",
            "# R\n\nUse `src/app.py` and `app/crud/user.py`.\nNot `src/gone.py` any more.\n",
        )
        self.assertEqual(
            self.ref_warnings(),
            ["! .claude/rules/r.md:4: `src/gone.py` does not exist [ref-path-missing]"],
        )

    def test_placeholders_globs_refs_and_non_paths_are_skipped(self):
        self.write(
            ".claude/rules/r.md",
            "# R\n\n`docs/plans/<KEY>-story.md` `src/**/*.py` `docs/{a}.md` `origin/main`\n"
            "`~/x/y.md` `/proc/1/cwd` `ops/pod-0` `10/minute` `application/json`\n"
            "`src/app.py:12` `src/app.py::test_x` `gone/x.md` <!-- ref-ok -->\n"
            "```bash\ncat `gone/y.md`\n```\n",
        )
        self.assertEqual(self.ref_warnings(), [])

    def test_plugin_files_check_only_plugin_paths_and_commands(self):
        self.write("p/.claude-plugin/plugin.json", json.dumps({"name": "pl"}))
        self.write(
            "p/skills/go/SKILL.md",
            "---\nname: go\ndescription: Go.\n---\n"
            "`${CLAUDE_PLUGIN_ROOT}/scripts/run.sh <PR>` `scripts/gone.sh` "
            "`.weside/config.json` `docs/plans/x.md` `/pl:go` `/pl:nope` `/other:x`\n",
        )
        self.write("p/scripts/run.sh", "echo\n")
        self.assertEqual(
            self.ref_warnings(),
            [
                "! p/skills/go/SKILL.md:5: `scripts/gone.sh` does not exist [ref-path-missing]",
                "! p/skills/go/SKILL.md:5: `/pl:nope` does not exist [ref-path-missing]",
            ],
        )

    def test_totals_report_only(self):
        self.write(".claude/rules/always.md", lines(3))
        self.write(".claude/rules/scoped.md", '---\npaths:\n  - "src/**"\n---\n' + lines(2))
        self.write(".weside/roles/ada.md", lines(4))
        self.write(".weside/roles/ada/notes.md", lines(5))
        self.write("skills/do/SKILL.md", "---\nname: do\ndescription: Does it.\n---\n" + lines(6))
        self.write("docs/CLAUDE.md", lines(2))
        code, out = self.run_gate()
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--totals"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, code, result.stdout)
        report = result.stdout.splitlines()
        # rules 3 + 6, role files 4 + 5, skill 10, AGENTS.md 3 + docs/CLAUDE.md 2
        self.assertEqual(
            report[:2],
            [
                "totals (lines): rules 9 (always-on 3, path-scoped 6) · role files 9 · skills 10"
                " · instruction files 5 · all 33",
                "role sums: no crew",
            ],
        )
        self.assertEqual(report[2:], out.splitlines())  # the findings as without the flag
        refused = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--totals", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(refused.returncode, 2)
        self.assertEqual(refused.stdout, "")


if __name__ == "__main__":
    unittest.main()


GENERIC_CREW = Path(__file__).with_name("fixtures") / "crew-v2-generic.json"
sys.path.insert(0, str(SCRIPT.parent))

import crew as crewlib  # noqa: E402
import render_process  # noqa: E402


class ProcessRenderTest(unittest.TestCase):
    """`process-render`: every role's rendered crew process within `BUDGET`; `--role-totals`."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name)
        self.root = self.ws / "app"
        for repo in ("app", "biz", "infra"):
            (self.ws / repo).mkdir()
        (self.root / ".weside").mkdir()
        (self.root / "AGENTS.md").write_text("# App\n\nShort.\n", encoding="utf-8")
        self.crew = json.loads(GENERIC_CREW.read_text(encoding="utf-8"))
        self.home = self.ws / "home"
        self.home.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def save(self, config: dict | None = None) -> None:
        (self.root / ".weside" / "crew.json").write_text(json.dumps(self.crew), encoding="utf-8")
        if config is not None:
            (self.root / ".weside" / "config.json").write_text(json.dumps(config))

    def gate(self, *extra: str) -> tuple[int, str]:
        result = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--root", str(self.root), *extra],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.returncode, result.stdout

    def inside(self, path: Path, crew: dict, t: render_process.Total) -> int:
        """A session's total minus the instruction files and rules outside its workplace."""
        work = crewlib.workplace_path(path, crew, t.slug) if t.slug else self.root
        return t.total - sum(
            n
            for part, p, n in t.rows
            if part in ("instructions", "rules")
            and not Path(p).resolve().is_relative_to(work.resolve())
        )

    def sums(self) -> dict[str, int]:
        """The inside sum per role, the largest of its sessions."""
        path = self.root / ".weside" / "crew.json"
        crew = crewlib.load(path)
        out = {}
        for role in render_process.all_roles():
            rows = render_process.total_rows(path, crew, role, self.home)
            if rows:
                out[role] = max(self.inside(path, crew, t) for t in rows)
        return out

    def test_a_repo_without_crew_is_skipped_and_a_fitting_crew_passes(self):
        code, out = self.gate()
        self.assertEqual(code, 0, out)
        self.save()
        code, out = self.gate()
        self.assertEqual(code, 0, out)
        self.assertNotIn("process-render", out)

    def test_ten_long_local_rules_go_red_naming_the_role(self):
        self.crew["local_rules"] = ["r" * 160] * 10
        self.save()
        code, out = self.gate()
        self.assertEqual(code, 1, out)
        self.assertRegex(
            out,
            r"✗ \.weside/crew\.json: rendered L0 for role master has \d{4,} chars > "
            rf"{render_process.BUDGET} "
            r"\[process-render\]",
        )
        self.assertNotIn("role worker has", out)

    def test_an_l0_within_the_budget_but_not_its_notice_reserve_goes_red(self):
        """The gate counts the crew notice reserve like ``--serves``: an L0 a notice line would
        push over the budget fails here, not silently in a session."""
        floor = render_process.BUDGET - render_process.NOTICE_CHARS
        rules: list[str] = []
        n = 0
        while n <= floor:  # grow the local rules one character at a time past the floor
            if not rules or len(rules[-1]) == 160:
                rules.append("")
            rules[-1] += "r"
            self.crew["local_rules"] = rules
            n = len(render_process.render_l0(crewlib._merge(self.crew)))
        self.assertLessEqual(n, render_process.BUDGET, "the probe overshot the budget itself")
        self.save()
        code, out = self.gate()
        counted = n + render_process.NOTICE_CHARS
        self.assertEqual(
            code, 1, f"an L0 of {n} chars ({counted} with the notice reserve) passed: {out}"
        )
        self.assertIn(
            f"rendered L0 for role master has {counted} chars > {render_process.BUDGET}", out
        )

    def test_a_refused_crew_is_an_error(self):
        self.crew["version"] = 1
        self.save()
        code, out = self.gate()
        self.assertEqual(code, 1, out)
        self.assertIn("not rendered: crew.json is version 1", out)

    def test_role_totals_pass_at_the_sums_and_go_red_one_char_below(self):
        self.save()
        sums = self.sums()
        self.assertEqual(
            set(sums),
            {
                *("product", "architecture", "acceptance", "machinery"),
                "coordinator",
                "escalation",
                "hr",
                "master",
                "worker",
                "specialist",
            },
        )
        self.save({"optimization": {"budget": {"role_total_chars": sums}}})
        code, out = self.gate("--role-totals", "--home", str(self.home))
        self.assertEqual(code, 0, out)
        self.assertIn(
            f"machinery Kit: {sums['machinery']} chars inside infra (limit machinery "
            f"{sums['machinery']}) · shared 0",
            out,
        )
        self.assertIn("shared: 0 chars (no limit): none", out)
        low = {**sums, "hr": sums["hr"] - 1}
        self.save({"optimization": {"budget": {"role_total_chars": low}}})
        code, out = self.gate("--role-totals", "--home", str(self.home))
        self.assertEqual(code, 1, out)
        self.assertIn(
            f"✗ .weside/config.json: role hr (hr Hana) loads {sums['hr']} chars inside biz > "
            f"{sums['hr'] - 1}",
            out,
        )
        rule = self.root / ".claude" / "rules" / "grow.md"
        rule.parent.mkdir(parents=True)
        rule.write_text("x", encoding="utf-8")
        self.save({"optimization": {"budget": {"role_total_chars": sums}}})
        code, out = self.gate("--role-totals", "--home", str(self.home))
        self.assertEqual(code, 1, out)
        self.assertIn(f"role master (master) loads {sums['master'] + 1} chars inside app", out)

    def test_shared_files_are_named_not_counted_against_a_role(self):
        """An ancestor `AGENTS.md` above every workplace is shared: it grows the shared line, no
        role; the key `shared` bounds that line alone."""
        self.save()
        sums = self.sums()
        self.save({"optimization": {"budget": {"role_total_chars": sums}}})
        ancestor = self.ws / "AGENTS.md"
        ancestor.write_text("w" * 1_234, encoding="utf-8")
        code, out = self.gate("--role-totals", "--home", str(self.home))
        self.assertEqual(code, 0, out)
        self.assertIn(
            f"master: {sums['master']} chars inside app (limit master {sums['master']}) · "
            "shared 1234",
            out,
        )
        self.assertIn(f"shared: 1234 chars (no limit): {ancestor.resolve()}", out)
        self.assertNotIn("[role-total]", out)
        tight = {**sums, "shared": 1_233}
        self.save({"optimization": {"budget": {"role_total_chars": tight}}})
        code, out = self.gate("--role-totals", "--home", str(self.home))
        self.assertEqual(code, 1, out)
        self.assertIn("✗ .weside/config.json: the shared files load 1234 chars > 1233", out)
        self.assertEqual(out.count("[role-total]"), 1, out)

    def test_a_role_without_limit_fails_closed_and_slack_asks_to_lower(self):
        self.save()
        sums = self.sums()
        partial = {k: v for k, v in sums.items() if k != "worker"}
        self.save({"optimization": {"budget": {"role_total_chars": partial}}})
        code, out = self.gate("--role-totals", "--home", str(self.home))
        self.assertEqual(code, 1, out)
        self.assertIn("no total limit for role worker [role-total]", out)
        loose = {**sums, "master": sums["master"] + 501}
        self.save({"optimization": {"budget": {"role_total_chars": loose}}})
        code, out = self.gate("--role-totals", "--home", str(self.home), "--slack", "500")
        self.assertEqual(code, 1, out)
        self.assertIn(f"lower `master` to {sums['master']} in .weside/config.json", out)
        code, out = self.gate("--role-totals", "--home", str(self.home))
        self.assertEqual(code, 0, out)

    def specialist_sums(self) -> dict[str, int]:
        path = self.root / ".weside" / "crew.json"
        rows = render_process.total_rows(path, crewlib.load(path), "specialist", self.home)
        return {f"specialist:{t.slug}": t.total for t in rows}

    def test_ci_skips_an_absent_workplace(self):
        """A CI checkout lacks the sibling repos: the control fails on the missing workplace,
        `--skip-absent` names the session instead."""
        self.save()
        sums = self.sums()
        self.save({"optimization": {"budget": {"role_total_chars": sums}}})
        shutil.rmtree(self.ws / "infra")
        code, out = self.gate("--role-totals", "--home", str(self.home))
        self.assertEqual(code, 1, out)
        self.assertIn("role machinery:", out)
        self.assertIn("is no directory", out)
        code, out = self.gate("--role-totals", "--home", str(self.home), "--skip-absent")
        self.assertEqual(code, 0, out)
        self.assertIn("machinery Kit: skipped, its workplace or an extra repo is absent", out)

    def test_a_member_key_wins_over_its_role_key(self):
        self.save()
        sums, members = self.sums(), self.specialist_sums()
        self.assertEqual(set(members), {"specialist:bo", "specialist:lex"})
        tight = {**sums, "specialist": 1, **members}
        self.save({"optimization": {"budget": {"role_total_chars": tight}}})
        code, out = self.gate("--role-totals", "--home", str(self.home), "--slack", "500")
        self.assertEqual(code, 0, out)
        self.assertIn(
            f"specialist Bo: {members['specialist:bo']} chars inside app (limit specialist:bo "
            f"{members['specialist:bo']}) · shared 0",
            out,
        )
        low = {**tight, "specialist:lex": members["specialist:lex"] - 1}
        self.save({"optimization": {"budget": {"role_total_chars": low}}})
        code, out = self.gate("--role-totals", "--home", str(self.home))
        self.assertEqual(code, 1, out)
        self.assertIn(f"role specialist (specialist Lex) loads {members['specialist:lex']}", out)

    def test_an_addendum_over_its_budget_or_repeating_l0_is_red(self):
        self.save()
        roles = self.root / ".weside" / "roles"
        roles.mkdir()
        l0_line = render_process.render_l0(crewlib.load(self.root / ".weside" / "crew.json"))
        line = next(x for x in l0_line.split("\n") if x.startswith("- **Masters work:**"))
        (roles / "ada.md").write_text(f"Local notes.\n\n{line}\n", encoding="utf-8")
        code, out = self.gate()
        self.assertEqual(code, 1, out)
        self.assertIn("✗ .weside/roles/ada.md:3: line repeats L0 [card-dup]", out)
        (roles / "ada.md").write_text("x" * 3_501, encoding="utf-8")
        code, out = self.gate()
        self.assertEqual(code, 1, out)
        self.assertIn("✗ .weside/roles/ada.md: 3501 chars > 3500 [card-size]", out)

    def test_totals_role_sum(self):
        """A crew session's line: card and addendum as ``card_parts`` gives them, plus the files in
        the folder beside the addendum."""
        self.save()
        roles = self.root / ".weside" / "roles"
        roles.mkdir()
        (roles / "ada.md").write_text(lines(4), encoding="utf-8")
        (roles / "ada").mkdir()
        (roles / "ada" / "notes.md").write_text(lines(5), encoding="utf-8")
        (roles / "ada" / "deep").mkdir()
        (roles / "ada" / "deep" / "more.md").write_text(lines(2), encoding="utf-8")
        path = self.root / ".weside" / "crew.json"
        card = len(
            render_process.card_parts(
                path, crewlib.load(path), "product", "ada", run_hooks=False
            ).card.splitlines()
        )
        code, _ = self.gate()
        code_totals, report = self.gate("--totals")
        self.assertEqual(code_totals, code, report)
        self.assertIn(
            f"role product Ada: {card + 11} (card {card} + addendum 4 + files 7)", report
        )
        self.assertRegex(report, r"role hr Hana: \d+ \(card \d+ \+ addendum 0 \+ files 0\)")


class RoleCardTest(unittest.TestCase):
    """`role-cards` over a plugin tree (`we/roles/`) rendered against the defaults."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cards = self.root / "we" / "roles"
        self.cards.mkdir(parents=True)
        self.card = (render_process.ROLES / "master.md").read_text(encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def gate(self) -> tuple[int, str]:
        result = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--root", str(self.root)],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.returncode, result.stdout

    def test_the_plugin_cards_pass(self):
        for card in render_process.ROLES.glob("*.md"):
            (self.cards / card.name).write_text(card.read_text(encoding="utf-8"))
        code, out = self.gate()
        self.assertEqual(code, 0, out)
        self.assertNotIn("[card-", out)

    def test_the_security_card_has_no_card_finding(self):
        for card in render_process.ROLES.glob("*.md"):
            (self.cards / card.name).write_text(card.read_text(encoding="utf-8"))
        self.assertTrue((self.cards / "security.md").is_file())
        code, out = self.gate()
        self.assertEqual(code, 0, out)
        self.assertNotIn("we/roles/security.md", out)

    def test_a_card_with_an_l0_line_copied_in_is_red(self):
        """Red arm of AC1: one L0 line pasted into the card."""
        line = "  the worker watches to green, its starter to the merge or its event line. Masters and companions start them"
        text = self.card.replace("## You never\n", f"## You never\n\n{line}\n", 1)
        self.assertNotEqual(text, self.card)
        (self.cards / "master.md").write_text(text, encoding="utf-8")
        code, out = self.gate()
        self.assertEqual(code, 1, out)
        number = text.split("\n").index(line) + 1
        self.assertIn(f"✗ we/roles/master.md:{number}: line repeats L0 [card-dup]", out)

    def test_a_reworded_l0_line_warns(self):
        line = "- Sessions talk directly to the owner of a question; the coordinator carries what goes to the human."
        (self.cards / "master.md").write_text(
            self.card.replace("## You never\n", f"## You never\n\n{line}\n", 1), encoding="utf-8"
        )
        code, out = self.gate()
        self.assertEqual(code, 0, out)
        self.assertIn("key terms repeat an L0 line [card-dup-terms]", out)

    def test_a_missing_heading_or_an_oversized_card_is_red(self):
        (self.cards / "master.md").write_text(
            self.card.replace("## At start", "## First moves") + "\n" + "y " * 1_800,
            encoding="utf-8",
        )
        code, out = self.gate()
        self.assertEqual(code, 1, out)
        self.assertIn("[card-headings]", out)
        self.assertRegex(out, r"✗ we/roles/master\.md: \d{4} chars > 5500 raw \[card-size\]")
