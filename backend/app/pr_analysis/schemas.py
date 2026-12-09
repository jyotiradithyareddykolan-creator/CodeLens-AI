"""Structured finding schemas.

``FindingDraft`` is what every producer (deterministic rule or validated AI reviewer)
must emit. ``confidence_label`` is a qualitative label derived from the evidence
(rule match, verified quote), never a model-reported probability.
"""

import hashlib
import re
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

Category = Literal["bug", "security", "performance", "breaking_change", "regression", "missing_test"]
Severity = Literal["critical", "high", "medium", "low", "info"]
Kind = Literal["confirmed_issue", "potential_risk"]
ConfidenceLabel = Literal["high", "medium", "low"]
Side = Literal["head", "base"]
Source = Literal["static_rule", "llm", "static_rule+llm"]

CATEGORIES = ("bug", "security", "performance", "breaking_change", "regression", "missing_test")
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
KIND_ORDER = {"confirmed_issue": 0, "potential_risk": 1}
CONFIDENCE_ORDER = {"high": 0, "medium": 1, "low": 2}


class FindingLocation(BaseModel):
    file_path: str = Field(min_length=1, max_length=1024)
    side: Side = "head"
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    hunk_id: Optional[str] = None
    symbol: Optional[str] = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def ordered(self) -> "FindingLocation":
        if self.end_line < self.start_line:
            raise ValueError("end_line must be >= start_line")
        return self


class ContextReference(BaseModel):
    source_id: str
    file_path: str
    start_line: int
    end_line: int
    commit_sha: Optional[str] = None


class FindingDraft(BaseModel):
    category: Category
    severity: Severity
    kind: Kind
    title: str = Field(min_length=3, max_length=200)
    explanation: str = Field(min_length=1, max_length=4000)
    suggestion: Optional[str] = Field(default=None, max_length=2000)
    location: FindingLocation
    evidence_ids: List[str] = Field(default_factory=list)
    source: Source = "static_rule"
    rule_id: Optional[str] = Field(default=None, max_length=100)
    confidence_label: ConfidenceLabel = "low"
    snippet: Optional[str] = None
    context_refs: List[ContextReference] = Field(default_factory=list)

    @field_validator("title", "explanation", "suggestion")
    @classmethod
    def strip(cls, value: Optional[str]) -> Optional[str]:
        return value.strip() if isinstance(value, str) else value

    def fingerprint(self) -> str:
        """Stable identity used to deduplicate findings within one analysis."""
        key = self.rule_id or " ".join(re.findall(r"[a-z0-9]+", self.title.lower())[:8])
        raw = "|".join([self.category, self.location.file_path, self.location.side,
                        str(self.location.start_line), key])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]

    def sort_key(self):
        return (SEVERITY_ORDER[self.severity], KIND_ORDER[self.kind], CONFIDENCE_ORDER[self.confidence_label],
                self.location.file_path, self.location.start_line)


# ------------------------------------------------------------------ AI reviewer output (lenient)

class ReviewerFinding(BaseModel):
    """One finding as returned by a model, before validation against the diff."""

    category: str
    severity: str = "medium"
    kind: str = "potential_risk"
    title: str = ""
    explanation: str = ""
    suggestion: Optional[str] = None
    file_path: str = ""
    side: str = "head"
    start_line: int = 0
    end_line: int = 0
    evidence_ids: List[str] = Field(default_factory=list)
    quoted_code: Optional[str] = None


class ReviewerOutput(BaseModel):
    findings: List[ReviewerFinding] = Field(default_factory=list)


class ImpactExplanation(BaseModel):
    finding_ref: str  # "B1", "B2" ... ids of deterministic breaking-change findings
    explanation: str


class ImpactOutput(BaseModel):
    breaking_explanations: List[ImpactExplanation] = Field(default_factory=list)
    regression_explanation: str = ""


class SummaryOutput(BaseModel):
    summary: str = ""
