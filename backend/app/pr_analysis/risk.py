"""Transparent regression-risk score.

A sum of named, capped factors (0-100). Every factor and its points are stored with
the analysis and shown in the report, so the level can be checked by hand. It is a
prioritisation aid, not a probability of failure.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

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
                skipped_files: int, direct_callers: int = 0, indirect_dependents: int = 0,
                untested_callers: int = 0, graph_confidence: Optional[str] = None) -> RiskAssessment:
    factors: List[RiskFactor] = []

    def add(name: str, points: int, detail: str) -> None:
        if points > 0:
            factors.append(RiskFactor(name, points, detail))

    add("size", min(25, changed_code_lines // 20), f"{changed_code_lines} changed lines in analysed code files")
    add("public_api", min(20, changed_public_symbols * 3), f"{changed_public_symbols} public functions/classes changed")
    add("breaking_changes", min(30, breaking_changes * 15), f"{breaking_changes} breaking API change(s) detected")
    add("dependents", min(15, importer_files), f"{importer_files} indexed file(s) import the changed files")
    # Dependency graph (Phase 6): confirmed call sites only; possible calls never add points.
    add("direct_callers", min(15, direct_callers * 2),
        f"{direct_callers} confirmed caller(s) of the changed symbols outside this PR (dependency graph)")
    add("indirect_dependents", min(10, indirect_dependents // 2),
        f"{indirect_dependents} symbol(s) depend on the changed code indirectly (dependency graph, depth <= 3)")
    add("untested_callers", min(10, untested_callers * 2),
        f"{untested_callers} confirmed caller(s) that no test calls (dependency graph)")
    if graph_confidence == "unavailable":
        add("graph_confidence", 5, "dependency graph unavailable: callers estimated from imports only")
    elif graph_confidence == "stale":
        add("graph_confidence", 3, "dependency graph built from a different version of some changed files")
    serious = [f for f in findings if f.kind == "confirmed_issue" and f.severity in ("critical", "high")
               and f.category in ("bug", "security")]
    add("serious_findings", min(30, len(serious) * 10), f"{len(serious)} confirmed high/critical bug or security issue(s)")
    if code_changed_without_tests:
        add("no_test_changes", 10, "code changed but no test files changed")
    add("unanalysed_files", min(10, skipped_files), f"{skipped_files} changed file(s) could not be analysed")
    score = min(100, sum(f.points for f in factors))
    level = next(name for threshold, name in LEVELS if score >= threshold)
    return RiskAssessment(score=score, level=level, factors=factors)
