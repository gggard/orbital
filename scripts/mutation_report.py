"""Summarize a mutmut run (docs/DEVELOPMENT.md, "Mutation testing").

    python scripts/mutation_report.py [--summary FILE] [--report FILE]

Reads `mutmut results --all true` and writes a Markdown table of each
module's mutants by outcome, with its score (killed out of those tests
reached), to --summary (default: stdout; the weekly workflow passes
$GITHUB_STEP_SUMMARY), and every surviving mutant's diff to --report.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

MUTMUT = str(Path(sys.executable).with_name("mutmut"))
# what mutmut calls each outcome, in table order
OUTCOMES = ["killed", "survived", "no tests", "timeout", "suspicious", "skipped"]


def results() -> dict[str, str]:
    """mutant name -> outcome, e.g. "orbital.crypto.x_encrypt__mutmut_3": "killed"."""
    out = subprocess.run(
        [MUTMUT, "results", "--all", "true"], capture_output=True, text=True, check=True
    ).stdout
    found = {}
    for line in out.splitlines():
        name, sep, outcome = line.strip().rpartition(": ")
        if sep and "__mutmut_" in name:
            found[name] = outcome.strip()
    return found


def module_of(mutant: str) -> str:
    """orbital.api.security.x_verify__mutmut_2 -> orbital.api.security"""
    function = mutant.split("__mutmut_")[0]
    return function.rsplit(".", 1)[0]


def summary(found: dict[str, str]) -> str:
    by_module: dict[str, Counter] = defaultdict(Counter)
    for mutant, outcome in found.items():
        by_module[module_of(mutant)][outcome] += 1
    lines = [
        "| Module | Score | " + " | ".join(o.capitalize() for o in OUTCOMES) + " |",
        "|---|---|" + "---|" * len(OUTCOMES),
    ]
    total: Counter = Counter()
    for module in sorted(by_module):
        counts = by_module[module]
        total.update(counts)
        lines.append(_row(module, counts))
    lines.append(_row("**all**", total))
    survivors = total["survived"]
    lines += ["", f"{survivors} surviving mutant(s): see the report artifact for their diffs."]
    return "\n".join(lines) + "\n"


def _row(name: str, counts: Counter) -> str:
    reached = counts["killed"] + counts["survived"] + counts["timeout"]
    score = f"{100 * counts['killed'] / reached:.0f}%" if reached else "-"
    return f"| {name} | {score} | " + " | ".join(str(counts[o]) for o in OUTCOMES) + " |"


def report(found: dict[str, str]) -> str:
    parts = ["# Surviving mutants", ""]
    for mutant in sorted(m for m, o in found.items() if o in ("survived", "no tests")):
        diff = subprocess.run([MUTMUT, "show", mutant], capture_output=True, text=True).stdout
        parts += [f"## {mutant} ({found[mutant]})", "", "```diff", diff.strip(), "```", ""]
    return "\n".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    found = results()
    if not found:
        print("no mutmut results (run `mutmut run` first)", file=sys.stderr)
        return 1
    text = summary(found)
    if args.summary:
        with args.summary.open("a") as f:
            f.write("## Mutation testing\n\n" + text)
    else:
        print(text)
    if args.report:
        args.report.write_text(report(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
