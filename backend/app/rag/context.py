"""Context assembly: turn ranked chunks into a prompt section within a token budget.

* Chunks are taken in fused-relevance order; each is rendered whole (chunks are
  syntax-aware slices, so code is never cut mid-construct). A chunk that does not fit
  the remaining budget is skipped and smaller, lower-ranked chunks may still fit.
* Duplicates (same chunk, or identical content elsewhere) are removed.
* Selected sources are presented grouped by file and ordered by line, so adjacent
  chunks of one file (e.g. parts of a split class) read together. Each source gets a
  stable id (``S1``, ``S2``, ...) that the model must use to cite; the backend later
  resolves ids to exact file paths and line ranges.
* Every line carries its real line number from the indexed file, so the model can
  cite sub-ranges, which are validated against the chunk's range.
* Size is measured with the project's conservative token estimator and the total
  rendered text never exceeds the budget.
"""

import re
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from app.core.config import settings
from app.indexing.tokens import estimate_tokens
from app.rag.retrieval import RetrievedChunk

SEPARATOR = "\n\n"


@dataclass
class ContextSource:
    source_id: str
    chunk_id: uuid.UUID
    file_path: str
    start_line: int
    end_line: int
    symbol: Optional[str]
    symbol_type: str
    commit_sha: str
    content: str
    relevance_rank: int
    fused_score: float
    tokens: int
    rendered: str = ""

    def lines(self) -> List[str]:
        lines = self.content.split("\n")
        if len(lines) > 1 and lines[-1] == "":
            lines = lines[:-1]
        return lines

    def snippet(self, start_line: int, end_line: int, max_lines: int = 200) -> str:
        """Exact source lines ``start_line..end_line`` (inclusive) of this chunk."""
        lines = self.lines()
        first = max(start_line, self.start_line) - self.start_line
        last = min(end_line, self.start_line + len(lines) - 1) - self.start_line
        return "\n".join(lines[first:last + 1][:max_lines])


@dataclass
class AssembledContext:
    sources: List[ContextSource]
    text: str
    tokens_used: int
    budget: int
    skipped_duplicates: int = 0
    skipped_over_budget: int = 0

    def by_id(self) -> Dict[str, ContextSource]:
        return {s.source_id: s for s in self.sources}

    def metadata(self) -> Dict[str, object]:
        return {
            "sources": len(self.sources),
            "tokens_used": self.tokens_used,
            "token_budget": self.budget,
            "skipped_duplicates": self.skipped_duplicates,
            "skipped_over_budget": self.skipped_over_budget,
        }


def _attr(value: object) -> str:
    return str(value).replace('"', "'").replace("<", "(").replace(">", ")").replace("\n", " ")


_DELIMITER = re.compile(r"<(\s*/?)(\s*sources?)", re.IGNORECASE)


def neutralize(text: str) -> str:
    """Stop repository text from closing or opening our delimiter tags, in any letter case
    and with stray whitespace (``</SOURCE>``, ``< /source>``)."""
    return _DELIMITER.sub(lambda m: "<\\" + m.group(1) + m.group(2), text)


def render_source(source: ContextSource, context_header: Optional[str] = None) -> str:
    attrs = (f'id="{source.source_id}" path="{_attr(source.file_path)}" '
             f'lines="{source.start_line}-{source.end_line}" kind="{_attr(source.symbol_type)}"')
    if source.symbol:
        attrs += f' symbol="{_attr(source.symbol)}"'
    attrs += f' commit="{_attr(source.commit_sha[:12])}"'
    body = []
    if context_header:
        body.append("enclosing: " + neutralize(context_header).replace("\n", " / "))
    width = len(str(source.start_line + len(source.lines())))
    for offset, line in enumerate(source.lines()):
        body.append(f"{str(source.start_line + offset).rjust(width)} | {neutralize(line)}")
    return f"<source {attrs}>\n" + "\n".join(body) + "\n</source>"


def assemble_context(hits: Sequence[RetrievedChunk], budget: Optional[int] = None) -> AssembledContext:
    budget = budget or settings.RAG_CONTEXT_TOKEN_BUDGET
    selected: List[ContextSource] = []
    headers: Dict[uuid.UUID, Optional[str]] = {}
    seen_ids, seen_content = set(), set()
    used = 0
    duplicates = over_budget = 0

    for rank, hit in enumerate(hits, start=1):
        chunk = hit.chunk
        content_key = chunk.content_hash or chunk.content
        if chunk.id in seen_ids or content_key in seen_content:
            duplicates += 1
            continue
        source = ContextSource(
            source_id="S?", chunk_id=chunk.id, file_path=hit.file_path, start_line=chunk.start_line,
            end_line=chunk.end_line, symbol=chunk.qualified_name or chunk.symbol_name,
            symbol_type=chunk.symbol_type, commit_sha=chunk.commit_sha, content=chunk.content,
            relevance_rank=rank, fused_score=hit.fused_score, tokens=0,
        )
        # Line numbers come from the chunk content itself so they always match the text.
        source.end_line = source.start_line + len(source.lines()) - 1
        # Measured with the longest possible id so renumbering never grows the text.
        probe = render_source(_with_id(source, f"S{len(hits)}"), chunk.context)
        cost = estimate_tokens(probe) + (estimate_tokens(SEPARATOR) if selected else 0)
        if used + cost > budget:
            over_budget += 1
            continue
        source.tokens = cost
        used += cost
        selected.append(source)
        headers[chunk.id] = chunk.context
        seen_ids.add(chunk.id)
        seen_content.add(content_key)

    # Present grouped by file (files ordered by their best-ranked chunk), then by line.
    best_rank: Dict[str, int] = {}
    for source in selected:
        best_rank[source.file_path] = min(best_rank.get(source.file_path, source.relevance_rank),
                                          source.relevance_rank)
    selected.sort(key=lambda s: (best_rank[s.file_path], s.file_path, s.start_line))
    for index, source in enumerate(selected, start=1):
        source.source_id = f"S{index}"
        source.rendered = render_source(source, headers[source.chunk_id])

    text = SEPARATOR.join(s.rendered for s in selected)
    tokens = estimate_tokens(text)
    # Guard: the estimator is not strictly additive, so verify and trim if ever needed.
    while selected and tokens > budget:
        dropped = max(selected, key=lambda s: s.relevance_rank)
        selected.remove(dropped)
        over_budget += 1
        text = SEPARATOR.join(s.rendered for s in selected)
        tokens = estimate_tokens(text)
    return AssembledContext(sources=selected, text=text, tokens_used=tokens, budget=budget,
                            skipped_duplicates=duplicates, skipped_over_budget=over_budget)


def _with_id(source: ContextSource, source_id: str) -> ContextSource:
    clone = ContextSource(**{**source.__dict__})
    clone.source_id = source_id
    return clone


@dataclass
class HistoryTurn:
    role: str  # "user" | "assistant"
    content: str


def select_history(turns: Sequence[HistoryTurn], max_messages: Optional[int] = None,
                   budget: Optional[int] = None) -> List[HistoryTurn]:
    """Most recent turns that fit the history budget, oldest first.

    Older turns are dropped first; a single turn longer than the remaining budget is
    shortened (prose, not code context) with an explicit marker.
    """
    max_messages = settings.RAG_HISTORY_MAX_MESSAGES if max_messages is None else max_messages
    budget = settings.RAG_HISTORY_TOKEN_BUDGET if budget is None else budget
    picked: List[HistoryTurn] = []
    used = 0
    for turn in reversed(list(turns)[-max_messages:] if max_messages else []):
        cost = estimate_tokens(turn.content)
        if used + cost <= budget:
            picked.append(turn)
            used += cost
            continue
        remaining = budget - used
        if remaining < 50:
            break
        text = turn.content
        while text and estimate_tokens(text + " [...]") > remaining:
            text = text[: int(len(text) * 0.8)]
        if text:
            picked.append(HistoryTurn(role=turn.role, content=text + " [...]"))
        break
    picked.reverse()
    return picked
