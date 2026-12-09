"""Transparent regression-risk score.

A sum of named, capped factors (0-100). Every factor and its points are stored with
the analysis and shown in the report, so the level can be checked by hand. It is a
prioritisation aid, not a probability of failure.
"""

from dataclasses import dataclass
from typing import Dict, List, Sequence

from app.pr_analysis.schemas import FindingDraft

LEVELS = ((55, "high"), (25, "medium"), (0, "low"))


@dataclass
class RiskFactor:
    name: str
    points: int
    detail: str

    def as_dict(self) -> Dict[str, object]:
        return {"name": self.name, "points": self.points, "detail": self.detail}


@dataclass
class RiskAssessment:
    score: int
    level: str
    factors: List[RiskFactor]


def assess_risk(*, changed_code_lines: int, changed_public_symbols: int, breaking_changes: int,
                importer_files: int, findings: Sequence[FindingDraft], code_changed_without_tests: bool,
                skipped_files: int) -> RiskAssessment:
    factors: List[RiskFactor] = []

    def add(name: str, points: int, detail: str) -> None:
        if points > 0:
            factors.append(RiskFactor(name, points, detail))

    add("size", min(25, changed_code_lines // 20), f"{changed_code_lines} changed lines in analysed code files")
    add("public_api", min(20, changed_public_symbols * 3), f"{changed_public_symbols} public functions/classes changed")
    add("breaking_changes", min(30, breaking_changes * 15), f"{breaking_changes} breaking API change(s) detected")
    add("dependents", min(15, importer_files), f"{importer_files} indexed file(s) import the changed files")
    serious = [f for f in findings if f.kind == "confirmed_issue" and f.severity in ("critical", "high")
               and f.category in ("bug", "security")]
    add("serious_findings", min(30, len(serious) * 10), f"{len(serious)} confirmed high/critical bug or security issue(s)")
    if code_changed_without_tests:
        add("no_test_changes", 10, "code changed but no test files changed")
    add("unanalysed_files", min(10, skipped_files), f"{skipped_files} changed file(s) could not be analysed")
    score = min(100, sum(f.points for f in factors))
    level = next(name for threshold, name in LEVELS if score >= threshold)
    return RiskAssessment(score=score, level=level, factors=factors)
