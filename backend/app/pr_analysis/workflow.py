"""LangGraph workflow for one pull request analysis.

    load_pr --(head moved)--> END (superseded)
       |
    fetch_changes -> map_symbols -> static_checks --(no AI / nothing reviewable)--> validate
                                          |
                                    gather_context
                     /          |            |              \\
             review_bug  review_security  review_performance  review_impact   (parallel)
                     \\          |            |              /
                                    validate -> missing_tests -> risk_score -> summarize
                                                                                 |
                                                       recheck_head --(moved)--> END (superseded)
                                                            |
                                                         persist -> END

Every node is a plain async function over a typed state; external services
(GitHub, Gemini, the database) come from ``AnalysisDeps`` so the graph runs against
fakes in tests. A reviewer failure is recorded for its category and never stops the
other branches. No checkpointer is used: a retried analysis starts from the top.
"""

import logging
import operator
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Any, Awaitable, Callable, Dict, List, Optional, Tuple, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import delete, select

from app.core.config import settings
from app.indexing.secret_scanner import redact_secrets, scan_text
from app.models import (
    Dependency,
    Finding,
    ImpactRelationship,
    IndexedFile,
    PRAnalysis,
    PRAnalysisFile,
    PullRequest,
)
from app.pr_analysis.changes import ChangedFile, PRChanges, collect_changes
from app.pr_analysis.graph_impact import (
    GraphEvidence,
    SymbolEvidence,
    describe_call_sites,
    load_graph_evidence,
    unavailable,
)
from app.pr_analysis.lifecycle import apply_pr_data, is_current, utcnow
from app.pr_analysis.reviewers import (
    FOCUS,
    IMPACT_SCHEMA,
    IMPACT_SYSTEM_PROMPT,
    REVIEWER_CATEGORIES,
    SUMMARY_SCHEMA,
    SUMMARY_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    ReviewClient,
    _reviewer_schema,
    build_impact_prompt,
    build_review_prompt,
    build_summary_prompt,
    parse_impact_output,
    parse_reviewer_output,
    parse_summary_output,
    safe_error,
)
from app.pr_analysis.risk import RiskAssessment, assess_risk
from app.pr_analysis.rules import RuleMatch, run_rules, secret_matches
from app.pr_analysis.schemas import CATEGORIES, FindingDraft, FindingLocation
from app.pr_analysis.symbols import FileSymbols, changed_symbols, compare_signatures, extract_symbols
from app.pr_analysis.tests_map import is_test_path, load_test_index, missing_tests
from app.pr_analysis.validation import apply_limits, deduplicate, validate_reviewer_findings
from app.rag.context import AssembledContext, assemble_context
from app.rag.generation import sanitize_links
from app.rag.query import analyze_query
from app.rag.retrieval import HybridRetriever, RetrievalFilters

logger = logging.getLogger(__name__)

# The graph state holds private repository code. LangGraph ships with LangSmith, which
# uploads run traces when these variables are enabled; force them off so no diff,
# source or prompt can leave this process through tracing.
for _var in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
    os.environ[_var] = "false"

MAX_IMPACT_ROWS = 200
MAX_REGRESSION_FINDINGS = 10
MAX_MISSING_TEST_FINDINGS = 10


class LeaseLostError(Exception):
    """The analysis was cancelled, superseded or re-claimed while running."""


@dataclass
class AnalysisDeps:
    session_factory: Any
    github: Any
    review_client: Optional[ReviewClient]
    analysis_id: uuid.UUID
    lease_token: str
    pull_request_id: uuid.UUID
    repository_id: uuid.UUID
    installation_id: int
    owner: str
    repo_name: str
    full_name: str
    pr_number: int
    base_sha: str
    head_sha: str
    title: str
    description: Optional[str]
    repo_indexed: bool
    index_commit: Optional[str]
    heartbeat: Callable[[str, int], Awaitable[bool]]
    ai_disabled_reason: Optional[str] = None
    started: float = field(default_factory=time.monotonic)

    async def beat(self, phase: str, progress: int) -> None:
        if not await self.heartbeat(phase, progress):
            raise LeaseLostError(phase)


def _merge_dicts(left: Dict[str, Any], right: Dict[str, Any]) -> Dict[str, Any]:
    return {**(left or {}), **(right or {})}


class AnalysisState(TypedDict, total=False):
    deps: AnalysisDeps
    superseded: bool
    superseded_reason: str
    github_pr: Dict[str, Any]
    changes: PRChanges
    symbols: Dict[str, Tuple[Optional[FileSymbols], Optional[FileSymbols]]]
    static_findings: List[FindingDraft]
    breaking_items: List[Dict[str, Any]]
    importers: Dict[str, List[Tuple[str, Optional[str]]]]
    graph: GraphEvidence
    impact_rows: List[Dict[str, Any]]
    context: Optional[AssembledContext]
    llm_findings: Annotated[List[FindingDraft], operator.add]
    rejections: Annotated[List[Dict[str, str]], operator.add]
    categories: Annotated[Dict[str, Dict[str, Any]], _merge_dicts]
    impact_explanations: Dict[str, str]
    regression_explanation: str
    findings: List[FindingDraft]
    dropped_by_limits: int
    test_info: Dict[str, Any]
    risk: RiskAssessment
    summary: str
    summary_source: str
    persisted: bool


# ------------------------------------------------------------------ helpers

def _hunk_id(file: ChangedFile, side: str, start: int, end: int) -> Optional[str]:
    for hunk in file.hunks:
        rng = hunk.new_range() if side == "head" else hunk.old_range()
        if rng and rng[0] <= end and start <= rng[1]:
            return hunk.hunk_id
    return None


def _rule_finding(file: ChangedFile, match: RuleMatch, side: str = "head") -> FindingDraft:
    snippet = file.head_snippet(match.start_line, match.end_line) if side == "head" \
        else file.base_snippet(match.start_line, match.end_line)
    hunk = _hunk_id(file, side, match.start_line, match.end_line)
    return FindingDraft(
        category=match.category, severity=match.severity, kind=match.kind, title=match.title[:200],
        explanation=match.explanation, suggestion=match.suggestion,
        location=FindingLocation(file_path=file.path, side=side, start_line=match.start_line,
                                 end_line=match.end_line, hunk_id=hunk),
        evidence_ids=[hunk] if hunk else [], source="static_rule", rule_id=match.rule_id,
        confidence_label="high" if match.kind == "confirmed_issue" else "medium",
        snippet=None if file.redact_all else snippet,
    )


def _added_text(file: ChangedFile) -> Tuple[str, List[int]]:
    lines, numbers = [], []
    for hunk in file.hunks:
        for line in hunk.lines:
            if line.kind == "add" and line.new_line is not None:
                lines.append(line.text)
                numbers.append(line.new_line)
    return "\n".join(lines), numbers


# ------------------------------------------------------------------ nodes

async def load_pr(state: AnalysisState) -> Dict[str, Any]:
    deps = state["deps"]
    await deps.beat("checking_head", 5)
    data = await deps.github.get_pull_request(deps.installation_id, deps.owner, deps.repo_name, deps.pr_number)
    head = str((data.get("head") or {}).get("sha") or "")
    base = str((data.get("base") or {}).get("sha") or "")
    if head != deps.head_sha or base != deps.base_sha:
        return {"github_pr": data, "superseded": True,
                "superseded_reason": "The pull request has newer commits than this analysis."}
    return {"github_pr": data, "superseded": False}


async def fetch_changes(state: AnalysisState) -> Dict[str, Any]:
    deps = state["deps"]
    await deps.beat("fetching_changes", 15)
    changes = await collect_changes(deps.github, deps.installation_id, deps.owner, deps.repo_name, deps.pr_number,
                                    deps.base_sha, deps.head_sha)
    return {"changes": changes}


async def map_symbols(state: AnalysisState) -> Dict[str, Any]:
    deps = state["deps"]
    await deps.beat("mapping_symbols", 30)
    symbols: Dict[str, Tuple[Optional[FileSymbols], Optional[FileSymbols]]] = {}
    for file in state["changes"].files:
        if not file.analyzed or not file.language:
            continue
        head = extract_symbols(file.path, file.language, file.head_text) if file.head_text is not None else None
        base_path = file.previous_path or file.path
        base = extract_symbols(base_path, file.language, file.base_text) if file.base_text is not None else None
        symbols[file.path] = (head, base)
        file.changed_symbols = [c.as_dict() for c in changed_symbols(head, base, file.added_lines,
                                                                      file.removed_lines)]
    return {"symbols": symbols}


async def _importers(deps: AnalysisDeps, paths: List[str]) -> Dict[str, List[Tuple[str, Optional[str]]]]:
    """Indexed files importing each changed path: ``path -> [(importer_path, imported_name)]``."""
    if not deps.repo_indexed or not paths:
        return {}
    result: Dict[str, List[Tuple[str, Optional[str]]]] = {}
    async with deps.session_factory() as session:
        targets = dict((await session.execute(
            select(IndexedFile.id, IndexedFile.file_path).where(
                IndexedFile.repository_id == deps.repository_id, IndexedFile.file_path.in_(paths[:500]))
        )).all())
        if not targets:
            return {}
        source_file = IndexedFile.__table__.alias("source_file")
        rows = (await session.execute(
            select(Dependency.target_file_id, source_file.c.file_path, Dependency.imported_name)
            .join(source_file, source_file.c.id == Dependency.source_file_id)
            .where(Dependency.repository_id == deps.repository_id, Dependency.relationship_type == "IMPORTS",
                   Dependency.target_file_id.in_(list(targets)))
        )).all()
    for target_id, importer, name in rows:
        path = targets[target_id]
        if importer != path:
            result.setdefault(path, []).append((importer, name))
    return result


async def _graph_evidence(deps: AnalysisDeps, changes: PRChanges) -> GraphEvidence:
    """Dependency-graph callers / dependents / tests of the changed symbols (merge-base names)."""
    if not deps.repo_indexed:
        return unavailable("The repository is not indexed.")
    base_files: Dict[str, Optional[str]] = {}
    wanted: List[Tuple[str, str]] = []
    for file in changes.files:
        if not file.analyzed or file.status == "added":
            continue
        base_path = file.previous_path or file.path
        base_files[base_path] = file.base_text
        for symbol in file.changed_symbols:
            if symbol.get("change") in ("modified", "removed") and symbol.get("name") != "<module>":
                wanted.append((base_path, str(symbol["name"])))
    try:
        async with deps.session_factory() as session:
            return await load_graph_evidence(session, deps.repository_id, base_files, wanted)
    except Exception as exc:  # the graph is supporting evidence: never fail the analysis on it
        logger.warning("Graph evidence failed for analysis %s: %s", deps.analysis_id, type(exc).__name__)
        return unavailable("The dependency graph could not be read.")


def _graph_note(deps, graph: GraphEvidence) -> Optional[str]:
    """Freshness of the graph evidence, in words (never presented as current when it is not)."""
    if not deps.repo_indexed:
        return None
    if not graph.used:
        return f"Dependency graph not used ({graph.reason}); impact estimated from imports only."
    notes = []
    if graph.graph_behind_index:
        notes.append("The dependency graph is older than the indexed snapshot; relationships may be outdated.")
    if graph.stale_files:
        notes.append(f"{len(graph.stale_files)} changed file(s) differ between the indexed commit and the PR base; "
                     "graph evidence for them may be outdated.")
    if graph.indexing_pending:
        notes.append("Indexing of a newer commit is pending; this analysis used the last published snapshot "
                     f"({(graph.index_commit or 'unknown')[:12]}).")
    return " ".join(notes) or None


def _graph_rows(graph: GraphEvidence, breaking_symbols: set) -> List[Dict[str, Any]]:
    """Frozen per-analysis snapshot of the graph relationships behind the report."""
    rows: List[Dict[str, Any]] = []
    seen = set()

    def add(row: Dict[str, Any]) -> None:
        key = (row["source_file_path"], row["source_symbol"], row["affected_file_path"], row["affected_symbol"])
        if key not in seen and len(rows) < MAX_IMPACT_ROWS:
            seen.add(key)
            rows.append(row)

    for key, evidence in graph.symbols.items():
        path, qualified = key.split("::", 1)
        common = {"source_symbol": qualified[:255], "source_file_path": path[:1024],
                  "graph_commit_sha": graph.graph_commit, "stale": path in graph.stale_files}
        # Confirmed calls first: a caller with both a confirmed and a possible call is confirmed.
        for site in sorted(evidence.callers, key=lambda c: not c.confirmed):
            impact_type = ("test" if site.is_test else "breaking" if qualified in breaking_symbols and site.confirmed
                           else "direct" if site.confirmed else "potential")
            add({**common, "affected_symbol": site.caller[:255], "affected_file_path": site.file_path[:1024],
                 "impact_type": impact_type, "depth": 1, "relationship_kind": site.relationship,
                 "resolution": site.resolution, "confidence": site.confidence, "source_line": site.line,
                 "score": None, "is_test": site.is_test, "affected_kind": site.kind or "module",
                 "description": None if site.confirmed else "Possible call (inferred or ambiguous), not confirmed."})
        for item in evidence.indirect + evidence.tests:
            if item.direct and item.relationship == "CALLS":
                continue  # already listed as a call site
            node = item.node
            add({**common, "affected_symbol": (node.qualified_name or "<module>")[:255],
                 "affected_file_path": (node.file_path or node.key)[:1024],
                 "impact_type": "test" if node.is_test else "potential" if item.possible else
                 ("direct" if item.direct else "indirect"),
                 "depth": item.depth, "relationship_kind": item.relationship[:30], "resolution": item.resolution,
                 "confidence": None, "source_line": item.via[-1].line if item.via else None,
                 "via": [step.model_dump() for step in item.via[-6:]], "score": item.score, "is_test": node.is_test,
                 "affected_kind": node.kind[:30], "description": item.explanation[:1000]})
    return rows


async def static_checks(state: AnalysisState) -> Dict[str, Any]:
    deps = state["deps"]
    await deps.beat("static_checks", 40)
    changes = state["changes"]
    symbols = state.get("symbols") or {}
    findings: List[FindingDraft] = []

    for file in changes.files:
        if file.skip_reason == "sensitive_filename" and file.status != "removed":
            findings.append(FindingDraft(
                category="security", severity="high", kind="potential_risk",
                title="File that usually holds secrets was changed",
                explanation=f"`{file.path}` has a name commonly used for credentials or keys (for example .env "
                            "files or private keys). Its content was not read, stored or sent to the AI reviewers. "
                            "Committed secrets stay in the repository history.",
                suggestion="Make sure no real credentials are committed; keep only placeholders in example files.",
                location=FindingLocation(file_path=file.path, side="head", start_line=1, end_line=1),
                source="static_rule", rule_id="sensitive-file", confidence_label="high"))
            continue
        if file.hunks:
            # Secrets on added lines of every changed file (configuration files included).
            text, numbers = _added_text(file)
            if text:
                if any(f.rule_id == "private_key" for f in scan_text(text)):
                    file.redact_all = True
                for match in secret_matches(text, set(range(1, len(numbers) + 1))):
                    match.start_line = match.end_line = numbers[match.start_line - 1]
                    draft = _rule_finding(file, match)
                    draft.snippet = None  # never store the line that holds the secret
                    findings.append(draft)
        if not file.analyzed or file.head_text is None or file.path not in symbols:
            continue
        head = symbols[file.path][0]
        if head is not None and head.tree is not None:
            for match in run_rules(file.language or "", head.tree, head.source, file.added_lines):
                findings.append(_rule_finding(file, match))

    # Breaking changes: public API differences between merge base and head.
    importers = await _importers(deps, [f.previous_path or f.path for f in changes.files if f.analyzed])
    graph = await _graph_evidence(deps, changes)
    changed_paths = {f.path for f in changes.files}
    head_texts = {f.path: f.head_text for f in changes.files if f.head_text is not None}
    added_names: Dict[str, str] = {}
    for path, (head, _base) in symbols.items():
        for symbol in (head.symbols if head else []):
            added_names.setdefault(symbol.qualified_name, path)

    breaking_items: List[Dict[str, Any]] = []
    for file in changes.files:
        pair = symbols.get(file.path)
        if not pair or pair[1] is None:
            continue
        head, base = pair
        base_path = file.previous_path or file.path
        users = importers.get(base_path, [])
        for change in compare_signatures(base, head if file.status != "removed" else None):
            top = change.qualified_name.split(".")[0]
            direct = sorted({imp for imp, name in users if name == top and (
                imp not in changed_paths or (head_texts.get(imp) and top in head_texts[imp]))})
            moved_to = added_names.get(change.qualified_name) if change.kind == "removed_symbol" else None
            if moved_to == file.path:
                moved_to = None
            evidence = graph.get(base_path, change.qualified_name) if graph.used else None
            short = change.qualified_name.split(".")[-1]
            sites = [c for c in (evidence.callers if evidence else [])
                     if c.file_path != base_path and (c.file_path not in changed_paths or (
                         head_texts.get(c.file_path) and short in head_texts[c.file_path]))]
            confirmed_sites = [c for c in sites if c.confirmed]
            if change.kind == "removed_symbol":
                side, sym = "base", change.base_symbol
            else:
                side, sym = "head", change.head_symbol or change.base_symbol
            confirmed = bool(direct or confirmed_sites) and not moved_to
            explanation = change.detail + " "
            if direct:
                explanation += (f"{len(direct)} indexed file(s) import `{top}` from this module: "
                                f"{', '.join(direct[:5])}{' ...' if len(direct) > 5 else ''}. ")
            if sites:
                explanation += describe_call_sites(
                    SymbolEvidence(key=evidence.key, callers=sites, indirect=evidence.indirect), graph, base_path) + " "
            if not direct and not confirmed_sites:
                explanation += "No indexed file imports it directly; callers outside the index (other services, " \
                               "published packages, dynamic imports) may still break. "
            if moved_to:
                explanation += f"A symbol with the same name now exists in `{moved_to}`; it may have been moved. "
            hunk = _hunk_id(file, side, sym.start_line, sym.end_line)
            snippet = file.base_snippet(sym.start_line, sym.start_line + 2) if side == "base" \
                else file.head_snippet(sym.start_line, sym.start_line + 2)
            ref = f"B{len(breaking_items) + 1}"
            findings.append(FindingDraft(
                category="breaking_change", severity="high" if confirmed else "medium",
                kind="confirmed_issue" if confirmed else "potential_risk",
                title=change.detail.rstrip(".")[:200], explanation=explanation.strip(),
                suggestion="Keep a compatible wrapper or default value, or update every caller in this PR.",
                location=FindingLocation(file_path=file.path if side == "head" else base_path, side=side,
                                         start_line=sym.start_line, end_line=sym.end_line, hunk_id=hunk,
                                         symbol=change.qualified_name),
                evidence_ids=[hunk] if hunk else [], source="static_rule", rule_id=f"api.{change.kind}:{ref}",
                confidence_label="high", snippet=snippet))
            breaking_items.append({"ref": ref, "detail": change.detail, "file_path": file.path, "side": side,
                                   "start_line": sym.start_line, "end_line": sym.end_line,
                                   "symbol": change.qualified_name, "importers": direct,
                                   "call_sites": [c.label() for c in confirmed_sites[:10]]})

    # Regression risk: changed public symbols that indexed code imports directly.
    breaking_symbols = {item["symbol"] for item in breaking_items}
    regression: List[Tuple[int, FindingDraft]] = []
    impact_rows: List[Dict[str, str]] = []
    for file in changes.files:
        base_path = file.previous_path or file.path
        users = importers.get(base_path, [])
        if not users and not graph.symbols:
            continue
        for symbol in file.changed_symbols:
            name = str(symbol["name"])
            top = name.split(".")[0]
            direct = sorted({imp for imp, imported in users if imported == top})
            evidence = graph.get(base_path, name) if graph.used else None
            callers = [c for c in (evidence.confirmed_callers if evidence else []) if c.file_path != base_path]
            caller_files = sorted({c.file_path for c in callers})
            dependents = sorted(set(direct) | set(caller_files))
            for importer, imported in users:
                if len(impact_rows) >= MAX_IMPACT_ROWS:
                    break
                if imported == top or (name == "<module>" and imported is None):
                    impact_rows.append({"source_symbol": name[:255], "source_file_path": file.path,
                                        "affected_symbol": (imported or "<module>")[:255],
                                        "affected_file_path": importer,
                                        "impact_type": "breaking" if name in breaking_symbols else "direct"})
            if (symbol.get("change") != "modified" or not symbol.get("is_public") or name in breaking_symbols
                    or not dependents or symbol.get("side") != "head"):
                continue
            start, end = int(symbol["start_line"]), int(symbol["end_line"])
            hunk = _hunk_id(file, "head", start, end)
            explanation = f"`{name}` was modified"
            if direct:
                explanation += f" and is imported by {', '.join(direct[:5])}{' ...' if len(direct) > 5 else ''}"
            explanation += ". "
            if evidence and callers:
                explanation += describe_call_sites(
                    SymbolEvidence(key=evidence.key, callers=callers, indirect=evidence.indirect), graph, base_path) + " "
            explanation += "Behaviour those callers rely on may change."
            regression.append((len(dependents), FindingDraft(
                category="regression", severity="medium" if len(dependents) >= 5 else "low", kind="potential_risk",
                title=f"Changed `{name}` is used by {len(dependents)} indexed file(s)",
                explanation=explanation,
                suggestion="Check the callers' expectations and cover them with tests.",
                location=FindingLocation(file_path=file.path, side="head", start_line=start, end_line=end,
                                         hunk_id=hunk, symbol=name),
                evidence_ids=[hunk] if hunk else [], source="static_rule",
                rule_id="impact.graph-callers" if caller_files else "impact.direct-importers",
                confidence_label="high", snippet=file.head_snippet(start, min(end, start + 2)))))
    regression.sort(key=lambda item: -item[0])
    findings.extend(draft for _, draft in regression[:MAX_REGRESSION_FINDINGS])
    # Graph relationships first (they carry call sites), then the import table.
    for row in impact_rows:
        row.update(relationship_kind="IMPORTS", resolution="resolved", depth=1,
                   graph_commit_sha=graph.graph_commit if graph.used else None)
    impact_rows = (_graph_rows(graph, breaking_symbols) + impact_rows)[:MAX_IMPACT_ROWS]

    categories = {
        "breaking_change": {"status": "completed", "method": "deterministic", "items": len(breaking_items)},
        "regression": {"status": "completed", "method": "deterministic",
                       "source": "dependency_graph" if graph.used else "imports",
                       "note": _graph_note(deps, graph),
                       **({} if deps.repo_indexed else {"note": "repository not indexed: importers unknown"})},
    }
    return {"static_findings": findings, "breaking_items": breaking_items,
            "importers": importers, "graph": graph,
            "impact_rows": impact_rows, "categories": categories}


def _reviewable(state: AnalysisState) -> bool:
    changes = state["changes"]
    return any(f.analyzed and not f.redact_all and f.hunks for f in changes.files)


def route_after_static(state: AnalysisState) -> str:
    deps = state["deps"]
    if deps.review_client is None or not _reviewable(state):
        return "validate"
    return "gather_context"


async def gather_context(state: AnalysisState) -> Dict[str, Any]:
    """Repository context from the Phase 4 hybrid retriever (keyword + symbol signals;
    no embedding call). Chunks of files changed in this PR are excluded: their head
    versions are in the diff, the index holds older versions."""
    deps = state["deps"]
    await deps.beat("gathering_context", 50)
    if not deps.repo_indexed:
        return {"context": None}
    changes = state["changes"]
    names: List[str] = []
    for file in changes.files:
        for symbol in file.changed_symbols:
            name = str(symbol["name"])
            if name != "<module>":
                names.append(name.split(".")[-1])
    names = list(dict.fromkeys(names))[:12]
    if not names:
        return {"context": None}
    analysis = analyze_query("Code that uses or relates to: " + ", ".join(f"`{n}`" for n in names))
    changed = {f.path for f in changes.files} | {f.previous_path for f in changes.files if f.previous_path}
    async with deps.session_factory() as session:
        result = await HybridRetriever().retrieve(session, deps.repository_id, analysis, query_vector=None,
                                                  filters=RetrievalFilters(), vector_status="not_used")
    hits = [hit for hit in result.chunks if hit.file_path not in changed]
    if not hits:
        return {"context": None}
    return {"context": assemble_context(hits, budget=settings.PR_ANALYSIS_CONTEXT_TOKEN_BUDGET)}


def _changed_names(state: AnalysisState) -> List[str]:
    return [str(s["name"]) for f in state["changes"].files for s in f.changed_symbols if s["name"] != "<module>"]


def make_reviewer(category: str):
    async def review(state: AnalysisState) -> Dict[str, Any]:
        deps = state["deps"]
        await deps.beat(f"review_{category}", 60)
        prompt = build_review_prompt(category, state["changes"], state.get("context"), deps.title,
                                     deps.description, deps.index_commit, _changed_names(state))
        if prompt is None:
            return {"categories": {category: {"status": "skipped", "reason": "No reviewable code changes."}}}
        focus_name, focus_list = FOCUS[category]
        system = SYSTEM_PROMPT.format(focus_name=focus_name, focus_list=focus_list, category=category)
        try:
            data = await deps.review_client.complete_json(system, prompt, _reviewer_schema(category))
            raw = parse_reviewer_output(data)
        except Exception as exc:  # one failing reviewer never stops the others
            logger.warning("PR reviewer %s failed for analysis %s: %s", category, deps.analysis_id,
                           type(exc).__name__)
            return {"categories": {category: {"status": "failed", "reason": safe_error(exc)}}}
        result = validate_reviewer_findings(raw, state["changes"], REVIEWER_CATEGORIES[category], category,
                                            state.get("context"), deps.head_sha)
        return {"llm_findings": result.accepted, "rejections": [r.as_dict() for r in result.rejected],
                "categories": {category: {"status": "completed", "method": "ai", "returned": len(raw),
                                          "accepted": len(result.accepted), "rejected": len(result.rejected),
                                          "downgraded": result.downgraded}}}

    review.__name__ = f"review_{category}"
    return review


async def review_impact(state: AnalysisState) -> Dict[str, Any]:
    """AI explanation of the deterministic breaking changes and regression risk."""
    deps = state["deps"]
    await deps.beat("review_impact", 60)
    items = state.get("breaking_items") or []
    importers = {path: [p for p, _ in users] for path, users in (state.get("importers") or {}).items()}
    if not items and not any(importers.values()):
        return {"categories": {"impact_explanation": {"status": "skipped",
                                                      "reason": "No API changes or importers to explain."}}}
    prompt = build_impact_prompt(items, importers, state["changes"], state.get("context"), deps.title,
                                 deps.description, deps.index_commit)
    try:
        output = parse_impact_output(await deps.review_client.complete_json(IMPACT_SYSTEM_PROMPT, prompt,
                                                                            IMPACT_SCHEMA))
    except Exception as exc:
        logger.warning("PR impact reviewer failed for analysis %s: %s", deps.analysis_id, type(exc).__name__)
        return {"categories": {"impact_explanation": {"status": "failed", "reason": safe_error(exc)}}}
    refs = {item["ref"] for item in items}
    explanations = {e.finding_ref: redact_secrets(sanitize_links(e.explanation.strip()))[:1500]
                    for e in output.breaking_explanations if e.finding_ref in refs and e.explanation.strip()}
    return {"impact_explanations": explanations,
            "regression_explanation": redact_secrets(sanitize_links(output.regression_explanation.strip()))[:2000],
            "categories": {"impact_explanation": {"status": "completed", "method": "ai",
                                                  "explained": len(explanations)}}}


async def validate(state: AnalysisState) -> Dict[str, Any]:
    deps = state["deps"]
    await deps.beat("validating", 75)
    static = list(state.get("static_findings") or [])
    explanations = state.get("impact_explanations") or {}
    for finding in static:
        if finding.rule_id and finding.rule_id.startswith("api.") and ":" in finding.rule_id:
            ref = finding.rule_id.split(":", 1)[1]
            if ref in explanations:
                finding.explanation = (finding.explanation + "\n\nImpact (AI explanation): "
                                       + explanations[ref])[:4000]
    for finding in static:  # B# refs are internal; keep stable rule ids
        if finding.rule_id and ":" in finding.rule_id:
            finding.rule_id = finding.rule_id.split(":", 1)[0]
    categories: Dict[str, Dict[str, Any]] = {}
    for category in ("bug", "security", "performance"):
        if category not in (state.get("categories") or {}):
            reason = deps.ai_disabled_reason if deps.review_client is None else "No reviewable code changes."
            categories[category] = {"status": "skipped" if deps.review_client is not None else "not_run",
                                    "reason": reason, "method": "deterministic_only"}
    merged = deduplicate(static + list(state.get("llm_findings") or []))
    return {"findings": merged, "categories": categories}


async def missing_tests_node(state: AnalysisState) -> Dict[str, Any]:
    deps = state["deps"]
    await deps.beat("checking_tests", 82)
    changes = state["changes"]
    code_files = [f for f in changes.files if f.analyzed and not f.is_test and f.status != "removed"]
    pr_tests = {f.path: f.head_text for f in changes.files if f.is_test and f.head_text is not None}
    if not code_files:
        return {"test_info": {"status": "skipped", "reason": "No non-test code changed."},
                "categories": {"missing_test": {"status": "skipped", "reason": "No non-test code changed."}}}
    async with deps.session_factory() as session:
        index = await load_test_index(session, deps.repository_id, deps.repo_indexed, pr_tests,
                                      [f.path for f in changes.files if f.status == "removed"])
    info = {"status": "completed", "test_files_examined": len(index.files),
            "from_pr": len(pr_tests), "index_available": deps.repo_indexed, "truncated": index.truncated,
            "index_commit": deps.index_commit}
    if not deps.repo_indexed and not pr_tests:
        info.update(status="not_checked",
                    reason="The repository is not indexed, so its test files could not be examined.")
        return {"test_info": info, "categories": {"missing_test": info}}
    pairs = [(f.path, s) for f in code_files for s in f.changed_symbols if s.get("side") == "head"]
    results = missing_tests(pairs, index, list(pr_tests))
    findings: List[FindingDraft] = []
    by_path = {f.path: f for f in code_files}
    graph: GraphEvidence = state.get("graph") or unavailable("not loaded")
    info["graph"] = graph.confidence
    for item in results[:MAX_MISSING_TEST_FINDINGS]:
        file = by_path[item.file_path]
        evidence = graph.get(file.previous_path or file.path, item.symbol) if graph.used else None
        graph_tests = sorted({t.node.label + f" ({t.node.file_path})" for t in evidence.confirmed_tests}) \
            if evidence else []
        possible_tests = sorted({t.node.label + f" ({t.node.file_path})" for t in evidence.possible_tests}
                                - set(graph_tests)) if evidence else []
        possible_note = (f" Possible (inferred or ambiguous, not confirmed) graph paths also lead from tests: "
                         f"{', '.join(possible_tests[:3])}{' ...' if len(possible_tests) > 3 else ''}."
                         if possible_tests else "")
        hunk = _hunk_id(file, "head", item.start_line, item.end_line)
        examined = (f"Examined {len(index.files)} test file(s)"
                    + (f" ({len(pr_tests)} changed in this PR)" if pr_tests else "")
                    + (f" from the index at commit {deps.index_commit[:12]}" if deps.repo_indexed and deps.index_commit
                       else "") + ".")
        confidence = "high" if not item.existing_references else "medium"
        if graph_tests and not item.existing_references:
            title = f"Tests reach `{item.symbol}` through the dependency graph but none were updated in this PR"
            explanation = (f"`{item.symbol}` was {item.change}. The dependency graph shows existing tests that "
                           f"reach it: {', '.join(graph_tests[:3])}{' ...' if len(graph_tests) > 3 else ''}. "
                           f"No test file changed in this PR references it. {examined}")
            severity, confidence = "low", "medium"
        elif item.existing_references:
            refs = ", ".join(f"{p}:{l}" for p, l in item.existing_references[:3])
            title = f"Tests reference `{item.symbol}` but none were updated in this PR"
            explanation = (f"`{item.symbol}` was {item.change} and existing tests mention it ({refs}), but no test "
                           f"file changed in this PR references it. {examined}")
            if graph_tests:
                explanation += f" The dependency graph confirms tests reach it: {', '.join(graph_tests[:3])}."
            explanation += possible_note
            severity = "low"
        else:
            title = f"No test references `{item.symbol}`"
            explanation = (f"`{item.symbol}` was {item.change} and no examined test file mentions its name. "
                           f"{examined} Tests may still exercise it indirectly through other functions.")
            if item.conventional_test_files:
                explanation += f" Conventional test file(s) exist: {', '.join(item.conventional_test_files)}."
            if evidence is not None:
                explanation += (" No test reaches it through a confirmed dependency-graph path either."
                                + possible_note if possible_tests
                                else " No test reaches it through the dependency graph either.")
            severity = "medium" if item.change == "added" else "low"
        findings.append(FindingDraft(
            category="missing_test", severity=severity, kind="potential_risk", title=title[:200],
            explanation=explanation, suggestion=f"Add or update a test that exercises `{item.symbol}`.",
            location=FindingLocation(file_path=item.file_path, side="head", start_line=item.start_line,
                                     end_line=item.end_line, hunk_id=hunk, symbol=item.symbol),
            evidence_ids=[hunk] if hunk else [], source="static_rule",
            rule_id="tests.graph-not-updated" if graph_tests and not item.existing_references else "tests.no-reference",
            confidence_label=confidence,
            snippet=file.head_snippet(item.start_line, item.start_line)))
    info["symbols_without_test_changes"] = len(results)
    merged = deduplicate(list(state.get("findings") or []) + findings)
    return {"findings": merged, "test_info": info,
            "categories": {"missing_test": {"status": "completed", "method": "deterministic",
                                            "findings": len(findings)}}}


async def risk_score(state: AnalysisState) -> Dict[str, Any]:
    deps = state["deps"]
    await deps.beat("scoring_risk", 88)
    changes = state["changes"]
    findings, dropped = apply_limits(state.get("findings") or [])
    code = [f for f in changes.files if f.analyzed and not f.is_test]
    public = sum(1 for f in code for s in f.changed_symbols if s.get("is_public") and s["name"] != "<module>")
    importer_files = {p for users in (state.get("importers") or {}).values() for p, _ in users}
    graph: GraphEvidence = state.get("graph") or unavailable("not loaded")
    changed = {f.previous_path or f.path for f in changes.files} | {f.path for f in changes.files}
    callers = {c.caller_key for s in graph.symbols.values() for c in s.confirmed_callers if c.file_path not in changed}
    indirect = {i.node.key for s in graph.symbols.values() for i in s.indirect if not i.direct} - callers
    risk = assess_risk(
        changed_code_lines=sum(f.additions + f.deletions for f in code), changed_public_symbols=public,
        breaking_changes=len(state.get("breaking_items") or []), importer_files=len(importer_files),
        findings=findings,
        code_changed_without_tests=bool(code) and not any(f.is_test for f in changes.files),
        skipped_files=sum(1 for f in changes.files if not f.analyzed and f.skip_reason not in (
            "unsupported_language", "excluded_directory", "excluded_pattern", "renamed_only")),
        direct_callers=len(callers), indirect_dependents=len(indirect), untested_callers=graph.untested_callers,
        graph_confidence=graph.confidence if deps.repo_indexed else None,
    )
    return {"findings": findings, "dropped_by_limits": dropped, "risk": risk}


def deterministic_summary(state: AnalysisState) -> str:
    changes = state["changes"]
    findings = state.get("findings") or []
    risk = state["risk"]
    analyzed = sum(1 for f in changes.files if f.analyzed)
    confirmed = [f for f in findings if f.kind == "confirmed_issue"]
    potential = [f for f in findings if f.kind == "potential_risk"]
    parts = [f"Analysed {analyzed} of {changes.total_files} changed file(s)."]
    if confirmed:
        by_cat: Dict[str, int] = {}
        for f in confirmed:
            by_cat[f.category] = by_cat.get(f.category, 0) + 1
        parts.append(f"{len(confirmed)} confirmed issue(s): "
                     + ", ".join(f"{n} {c.replace('_', ' ')}" for c, n in sorted(by_cat.items())) + ".")
    else:
        parts.append("No confirmed issues were found.")
    if potential:
        parts.append(f"{len(potential)} potential risk(s) need a human look.")
    parts.append(f"Regression risk: {risk.level} (score {risk.score}/100).")
    not_run = [c for c, info in (state.get("categories") or {}).items() if info.get("status") in ("failed", "not_run")]
    if not_run:
        parts.append("Not analysed by AI: " + ", ".join(sorted(not_run)) + ".")
    return " ".join(parts)


async def summarize(state: AnalysisState) -> Dict[str, Any]:
    deps = state["deps"]
    await deps.beat("summarizing", 92)
    fallback = deterministic_summary(state)
    if deps.review_client is None:
        return {"summary": fallback, "summary_source": "deterministic"}
    findings = state.get("findings") or []
    facts = {
        "findings": [{"category": f.category, "severity": f.severity, "kind": f.kind, "title": f.title,
                      "file": f.location.file_path, "lines": [f.location.start_line, f.location.end_line]}
                     for f in findings[:30]],
        "risk": {"level": state["risk"].level, "score": state["risk"].score,
                 "factors": [x.as_dict() for x in state["risk"].factors]},
        "changed_files": [f.path for f in state["changes"].files][:40],
        "categories_not_analysed": [c for c, info in (state.get("categories") or {}).items()
                                    if info.get("status") in ("failed", "not_run")],
    }
    try:
        output = parse_summary_output(await deps.review_client.complete_json(
            SUMMARY_SYSTEM_PROMPT, build_summary_prompt(deps.title, deps.description, facts), SUMMARY_SCHEMA))
        text = redact_secrets(sanitize_links(output.summary.strip()))[:2000]
    except Exception as exc:
        logger.warning("PR summary failed for analysis %s: %s", deps.analysis_id, type(exc).__name__)
        return {"summary": fallback, "summary_source": "deterministic",
                "categories": {"summary": {"status": "failed", "reason": safe_error(exc)}}}
    if not text:
        return {"summary": fallback, "summary_source": "deterministic"}
    return {"summary": text, "summary_source": "llm"}


async def recheck_head(state: AnalysisState) -> Dict[str, Any]:
    deps = state["deps"]
    await deps.beat("rechecking_head", 96)
    data = await deps.github.get_pull_request(deps.installation_id, deps.owner, deps.repo_name, deps.pr_number)
    head = str((data.get("head") or {}).get("sha") or "")
    base = str((data.get("base") or {}).get("sha") or "")
    if head != deps.head_sha or base != deps.base_sha:
        return {"github_pr": data, "superseded": True,
                "superseded_reason": "New commits were pushed while the analysis was running."}
    return {"github_pr": data}


def route_superseded(next_node: str):
    def route(state: AnalysisState) -> str:
        return END if state.get("superseded") else next_node
    return route


def build_stats(state: AnalysisState) -> Dict[str, Any]:
    deps = state["deps"]
    changes = state["changes"]
    skipped: Dict[str, int] = {}
    for f in changes.files:
        if f.skip_reason:
            skipped[f.skip_reason] = skipped.get(f.skip_reason, 0) + 1
    usage = getattr(deps.review_client, "usage", None) if deps.review_client is not None else None
    return {
        "files": {"total": changes.total_files, "analyzed": sum(1 for f in changes.files if f.analyzed),
                  "skipped": skipped, "listing_source": changes.listing_source,
                  "truncated": changes.files_truncated},
        "hunks": sum(len(f.hunks) for f in changes.files),
        "categories": state.get("categories") or {},
        "rejected_ai_findings": (state.get("rejections") or [])[:30],
        "rejected_ai_findings_total": len(state.get("rejections") or []),
        "dropped_by_limits": state.get("dropped_by_limits") or 0,
        "risk_factors": [f.as_dict() for f in state["risk"].factors],
        "regression_explanation": state.get("regression_explanation") or None,
        "tests": state.get("test_info") or {},
        "ai": {"enabled": deps.review_client is not None, "disabled_reason": deps.ai_disabled_reason,
               "model": getattr(deps.review_client, "model", None) if deps.review_client is not None else None,
               "usage": usage or {}},
        "context": state["context"].metadata() if state.get("context") is not None else None,
        "graph": (state.get("graph") or unavailable("not loaded")).stats(),
        "index": {"indexed": deps.repo_indexed, "commit": deps.index_commit,
                  "matches_merge_base": bool(deps.index_commit) and deps.index_commit == changes.merge_base_sha},
        "duration_seconds": round(time.monotonic() - deps.started, 2),
    }


async def persist(state: AnalysisState) -> Dict[str, Any]:
    """Write the report in one transaction, only if this worker still holds the lease
    and the PR still points at the analysed base/head."""
    deps = state["deps"]
    changes = state["changes"]
    findings = state.get("findings") or []
    async with deps.session_factory() as session:
        analysis = (await session.execute(select(PRAnalysis).where(PRAnalysis.id == deps.analysis_id)
                                          .with_for_update())).scalar_one_or_none()
        if analysis is None or analysis.lease_token != deps.lease_token or analysis.status != "running":
            raise LeaseLostError("persist")
        pr = (await session.execute(select(PullRequest).where(PullRequest.id == deps.pull_request_id)
                                    .with_for_update())).scalar_one()
        if state.get("github_pr"):
            apply_pr_data(pr, state["github_pr"])
        if not is_current(analysis, pr):
            await session.rollback()
            return {"superseded": True, "superseded_reason": "The pull request moved to newer commits."}
        for model in (Finding, PRAnalysisFile, ImpactRelationship):
            await session.execute(delete(model).where(model.pr_analysis_id == analysis.id))
        for file in changes.files:
            session.add(PRAnalysisFile(
                pr_analysis_id=analysis.id, path=file.path[:1024], previous_path=file.previous_path,
                status=file.status[:20], language=file.language, is_test=file.is_test, additions=file.additions,
                deletions=file.deletions, head_blob_sha=file.head_blob_sha, analyzed=file.analyzed,
                skip_reason=file.skip_reason, changed_symbols=file.changed_symbols[:100] or None,
                hunks=None if file.redact_all else (file.stored_hunks() or None),
                patch_truncated=file.patch_truncated))
        for finding in findings:
            session.add(Finding(
                pr_analysis_id=analysis.id, category=finding.category, severity=finding.severity,
                title=finding.title, description=finding.explanation, evidence=", ".join(finding.evidence_ids) or None,
                file_path=finding.location.file_path, start_line=finding.location.start_line,
                end_line=finding.location.end_line, suggestion=finding.suggestion, confidence=0.0,
                kind=finding.kind, confidence_label=finding.confidence_label, source=finding.source,
                rule_id=finding.rule_id, side=finding.location.side,
                commit_sha=deps.head_sha if finding.location.side == "head" else changes.merge_base_sha,
                symbol=finding.location.symbol, hunk_id=finding.location.hunk_id, snippet=finding.snippet,
                context_refs=[r.model_dump() for r in finding.context_refs] or None,
                fingerprint=finding.fingerprint()))
        for row in state.get("impact_rows") or []:
            session.add(ImpactRelationship(pr_analysis_id=analysis.id, **row))
        risk = state["risk"]
        now = utcnow()
        analysis.status = "completed"
        analysis.summary = state.get("summary")
        analysis.summary_source = state.get("summary_source")
        analysis.total_findings = len(findings)
        analysis.risk_level = risk.level
        analysis.risk_score = risk.score
        analysis.merge_base_sha = changes.merge_base_sha
        analysis.index_commit_sha = deps.index_commit
        analysis.stats = build_stats(state)
        analysis.completed_at = now
        analysis.progress = 100
        analysis.phase = None
        analysis.lease_token = None
        analysis.error_message = None
        pr.latest_analysis_id = analysis.id
        await session.commit()
    return {"persisted": True}


def build_graph():
    graph = StateGraph(AnalysisState)
    graph.add_node("load_pr", load_pr)
    graph.add_node("fetch_changes", fetch_changes)
    graph.add_node("map_symbols", map_symbols)
    graph.add_node("static_checks", static_checks)
    graph.add_node("gather_context", gather_context)
    reviewers = []
    for category in ("bug", "security", "performance"):
        name = f"review_{category}"
        graph.add_node(name, make_reviewer(category))
        reviewers.append(name)
    graph.add_node("review_impact", review_impact)
    reviewers.append("review_impact")
    graph.add_node("validate", validate)
    graph.add_node("missing_tests", missing_tests_node)
    graph.add_node("risk_score", risk_score)
    graph.add_node("summarize", summarize)
    graph.add_node("recheck_head", recheck_head)
    graph.add_node("persist", persist)

    graph.add_edge(START, "load_pr")
    graph.add_conditional_edges("load_pr", route_superseded("fetch_changes"), ["fetch_changes", END])
    graph.add_edge("fetch_changes", "map_symbols")
    graph.add_edge("map_symbols", "static_checks")
    graph.add_conditional_edges("static_checks", route_after_static, ["gather_context", "validate"])
    for name in reviewers:
        graph.add_edge("gather_context", name)
    graph.add_edge(reviewers, "validate")
    graph.add_edge("validate", "missing_tests")
    graph.add_edge("missing_tests", "risk_score")
    graph.add_edge("risk_score", "summarize")
    graph.add_edge("summarize", "recheck_head")
    graph.add_conditional_edges("recheck_head", route_superseded("persist"), ["persist", END])
    graph.add_edge("persist", END)
    return graph.compile()


_GRAPH = None


def get_graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_graph()
    return _GRAPH
