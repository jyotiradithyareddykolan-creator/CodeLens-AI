"""Deterministic query analysis for code questions.

No LLM call: identifiers, file references, intent and search terms are extracted with
regular expressions, which is fast, free and predictable. The output drives keyword
search (``tsquery``), exact symbol/path lookups and how much cross-file context the
answer needs.
"""

import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

# Words that carry no retrieval signal in questions about code.
STOPWORDS = frozenset("""
a about above after again all also am an and any are as at be because been before being
below between both but by can could did do does doing done down during each either else
every few for from further get gets got had has have having he her here hers him his how
i if in into is it its itself just let lets like me might more most much must my no nor
not now of off on once only or other our out over own please same shall she should show
so some such tell than that the their them then there these they this those through to
too under until up us use used uses using very via was we were what when where which
while who whom why will with within would you your explain describe find give list mean
means work works working happen happens happening implemented implement implementation
code codebase file files function functions method methods class classes module modules
part parts thing things way ways defined define handled handle handles related
responsible actually
""".split())

# Words that indicate the question spans several files/components.
BROAD_HINTS = re.compile(
    r"\b(architecture|overall|overview|flow|pipeline|end[- ]to[- ]end|lifecycle|across|"
    r"structure|organi[sz]ed|high[- ]level|trace|walk me through|dependencies|dependency|"
    r"circular|relationship|interact|interaction|request flow|data flow|how does .* work)\b",
    re.IGNORECASE,
)
CALLER_HINTS = re.compile(r"\b(call|calls|called|calling|callers?|uses?|used by|invokes?|references?)\b",
                          re.IGNORECASE)
DEFINITION_HINTS = re.compile(r"\b(where is|where are|defined|definition|declared|located|configured)\b",
                              re.IGNORECASE)
FOLLOW_UP_HINTS = re.compile(r"\b(it|its|this|that|these|those|there|them|above|previous|same)\b",
                             re.IGNORECASE)

_BACKTICK = re.compile(r"`([^`\n]{1,200})`")
_FILE_REF = re.compile(
    r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:py|pyi|js|jsx|mjs|cjs|ts|tsx|mts|cts|json|ya?ml|toml|md|ini|cfg|sql|html|css))\b"
)
_PATH_REF = re.compile(r"(?<![\w/.-])((?:[\w.-]+/){1,}[\w.-]+)")
_SNAKE = re.compile(r"\b[A-Za-z_][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b")
_CAMEL = re.compile(r"\b[a-z][a-z0-9]*(?:[A-Z][a-z0-9]*)+\b")
_PASCAL = re.compile(r"\b(?:[A-Z][a-z0-9]+){2,}\b|\b[A-Z]{2,}[a-z][A-Za-z0-9]*\b")
_DOTTED = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+(?:\(\))?")
_CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\(\)")
_WORD = re.compile(r"[A-Za-z0-9_]+")
_IDENT_PIECES = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")

# Common spellings in code for words used in questions (expansion, not replacement).
SYNONYMS = {
    "authentication": ("auth",), "authenticate": ("auth",), "authenticated": ("auth",),
    "authorization": ("auth", "permission"), "configuration": ("config", "settings"),
    "configured": ("config", "settings"), "configure": ("config", "settings"),
    "database": ("db", "session", "engine"), "repository": ("repo",), "repositories": ("repo",),
    "dependencies": ("dependency", "import"), "environment": ("env",), "password": ("pwd",),
    "message": ("msg",), "request": ("req",), "response": ("resp",),
}
_SUFFIXES = ("ations", "ation", "ing", "ies", "ed", "es", "s")

MAX_TERMS = 24
MAX_IDENTIFIERS = 12


def stem(word: str) -> str:
    """Crude suffix stripping for prefix matching (``indexed`` -> ``index``)."""
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def split_identifier(identifier: str) -> List[str]:
    """``getUserName`` / ``get_user_name`` / ``HTTPServer`` -> lower-case pieces."""
    return [p.lower() for p in _IDENT_PIECES.findall(identifier) if p]


def _unique(items: Sequence[str]) -> List[str]:
    seen, out = set(), []
    for item in items:
        key = item.lower()
        if item and key not in seen:
            seen.add(key)
            out.append(item)
    return out


@dataclass
class QueryAnalysis:
    question: str
    identifiers: List[str] = field(default_factory=list)
    file_references: List[str] = field(default_factory=list)
    keywords: List[str] = field(default_factory=list)
    intent: str = "general"  # general | definition | usage | broad
    needs_broad_context: bool = False
    is_follow_up: bool = False
    # The text embedded for vector search (question, plus prior question for follow-ups).
    retrieval_text: str = ""

    def tsquery(self) -> Optional[str]:
        """PostgreSQL ``to_tsquery('simple', ...)`` expression, or None if no terms.

        Only ``[a-z0-9]`` survives, so user input can never inject tsquery syntax.
        Identifiers become phrase groups (``create <-> user``) plus the whole
        lower-cased identifier for camelCase names, which the index also stores whole.
        """
        groups: List[str] = []
        for ident in self.identifiers:
            base = ident.split(".")[-1].rstrip("()")
            pieces = [p for p in split_identifier(base) if p.isalnum()]
            if not pieces:
                continue
            phrase = " <-> ".join(pieces)
            whole = re.sub(r"[^a-z0-9]", "", base.lower())
            if len(pieces) > 1 and whole and "_" not in base:
                groups.append(f"({whole} | ({phrase}))")
            else:
                groups.append(f"({phrase})" if len(pieces) > 1 else phrase)
        for word in self.keywords:
            token = re.sub(r"[^a-z0-9]", "", word.lower())
            if not token:
                continue
            root = stem(token)
            # Prefix match on the stem: ``indexed`` also finds ``index``/``indexing``.
            groups.append(f"{root}:*" if len(root) >= 4 else token)
        groups = _unique(groups)[:MAX_TERMS]
        return " | ".join(groups) if groups else None

    def terms(self) -> List[str]:
        """Flat lower-case search terms (identifier pieces and keywords)."""
        out: List[str] = []
        for ident in self.identifiers:
            whole = re.sub(r"[^a-z0-9]", "", ident.split(".")[-1].lower())
            out.extend(split_identifier(ident.split(".")[-1]))
            if whole:
                out.append(whole)
        out.extend(k.lower() for k in self.keywords)
        return _unique([t for t in out if t.isalnum()])[:MAX_TERMS]

    def symbol_names(self) -> List[str]:
        """Candidate exact symbol names (``auth.verify_token`` -> ``verify_token``)."""
        names = []
        for ident in self.identifiers:
            last = ident.split(".")[-1].rstrip("()")
            if last and "/" not in last:
                names.append(last)
        return _unique(names)


def analyze_query(question: str, previous_question: Optional[str] = None) -> QueryAnalysis:
    text = question.strip()
    identifiers: List[str] = []
    file_refs: List[str] = []

    for quoted in _BACKTICK.findall(text):
        quoted = quoted.strip()
        if _FILE_REF.fullmatch(quoted) or "/" in quoted:
            file_refs.append(quoted)
        elif re.fullmatch(r"[A-Za-z_][\w.]*(\(\))?", quoted):
            identifiers.append(quoted.rstrip("()"))
    file_refs += _FILE_REF.findall(text)
    file_refs += [p for p in _PATH_REF.findall(text) if not p.startswith(("http", "www"))]
    file_refs = _unique([f.strip("/.") for f in file_refs if len(f) > 2])

    scrubbed = text
    for ref in file_refs:
        scrubbed = scrubbed.replace(ref, " ")
    for pattern in (_DOTTED, _SNAKE, _CAMEL, _PASCAL):
        identifiers += [m.rstrip("()") for m in pattern.findall(scrubbed)]
    identifiers += _CALL.findall(scrubbed)
    identifiers = _unique([i for i in identifiers if i.lower() not in STOPWORDS])[:MAX_IDENTIFIERS]

    ident_lower = {i.lower() for i in identifiers}
    keywords = []
    for word in _WORD.findall(scrubbed):
        lw = word.lower()
        if lw in STOPWORDS or lw in ident_lower or len(lw) < 3 or lw.isdigit():
            continue
        keywords.append(lw)
    # File name stems are useful keywords too (``auth_service.py`` -> auth, service).
    for ref in file_refs:
        stem = ref.rsplit("/", 1)[-1].split(".")[0]
        keywords += [p for p in split_identifier(stem) if len(p) >= 3 and p not in STOPWORDS]
    for word in list(keywords):
        keywords += list(SYNONYMS.get(word, ()))
    keywords = _unique(keywords)[:MAX_TERMS]

    broad = bool(BROAD_HINTS.search(text))
    if broad:
        intent = "broad"
    elif CALLER_HINTS.search(text) and identifiers:
        intent = "usage"
    elif DEFINITION_HINTS.search(text):
        intent = "definition"
    else:
        intent = "general"

    word_count = len(_WORD.findall(text))
    follow_up = bool(previous_question) and (
        (word_count <= 12 and bool(FOLLOW_UP_HINTS.search(text)) and not identifiers and not file_refs)
        or text.lower().startswith(("and ", "what about", "how about", "why", "also"))
    )
    retrieval_text = f"{previous_question.strip()}\n{text}" if follow_up and previous_question else text
    analysis = QueryAnalysis(
        question=text, identifiers=identifiers, file_references=file_refs, keywords=keywords,
        intent=intent, needs_broad_context=broad, is_follow_up=follow_up, retrieval_text=retrieval_text,
    )
    if follow_up and previous_question:
        prior = analyze_query(previous_question)
        analysis.identifiers = _unique(analysis.identifiers + prior.identifiers)[:MAX_IDENTIFIERS]
        analysis.file_references = _unique(analysis.file_references + prior.file_references)
        analysis.keywords = _unique(analysis.keywords + prior.keywords)[:MAX_TERMS]
    return analysis
