"""Chat orchestration: one user question -> grounded, cited assistant answer.

Order of work per question (the route handler has already checked authentication,
conversation/repository ownership and that the repository is indexed):

1. load recent conversation history (bounded query);
2. analyze the question deterministically;
3. embed it with Gemini (vector search is skipped, not fatal, if this fails);
4. hybrid retrieval restricted to this repository;
5. context assembly within the token budget;
6. end the read transaction (no DB connection is held during the model call);
7. generate with Gemini, unless nothing relevant was retrieved, in which case the
   answer says so without calling the model;
8. validate citations against the retrieved chunks;
9. persist the user message and the assistant answer in one transaction.

Nothing is persisted when generation fails, so the user can simply retry.
"""

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.indexing.embeddings import EmbeddingError, GeminiEmbedder
from app.models import Conversation, Message, Repository
from app.rag.context import HistoryTurn, assemble_context, select_history
from app.rag.generation import (
    GeminiAnswerGenerator,
    GenerationConfigurationError,
    ModelAnswer,
    ValidatedAnswer,
    validate_answer,
)
from app.rag.query import analyze_query
from app.rag.retrieval import HybridRetriever, RetrievalFilters, summarize_hits

logger = logging.getLogger(__name__)

DEFAULT_TITLE = "New Conversation"
TITLE_MAX_CHARS = 80


def title_from_question(question: str) -> str:
    """Conversation title from the first question (no LLM call)."""
    text = " ".join(question.split())
    if len(text) <= TITLE_MAX_CHARS:
        return text or DEFAULT_TITLE
    cut = text[:TITLE_MAX_CHARS].rsplit(" ", 1)[0]
    return (cut or text[:TITLE_MAX_CHARS]).rstrip(" ,.;:") + "…"


def insufficient_answer(repository: str) -> ValidatedAnswer:
    return ValidatedAnswer(
        answer=(f"I could not find code in the indexed snapshot of **{repository}** that is relevant to this "
                "question, so I can't answer it confidently.\n\nTry naming a specific file, function, class or "
                "feature, or rephrase the question using terms that appear in the code."),
        citations=[], relevant_files=[], relationships="", evidence="insufficient",
    )


class ConversationDeletedError(Exception):
    """The conversation was deleted while its answer was being generated."""


@dataclass
class ChatTurnResult:
    user_message: Message
    assistant_message: Message
    conversation: Conversation


class ChatService:
    def __init__(self, *, retriever: Optional[HybridRetriever] = None,
                 embedder_factory: Callable[[], GeminiEmbedder] = GeminiEmbedder,
                 generator_factory: Callable[[], GeminiAnswerGenerator] = GeminiAnswerGenerator):
        self.retriever = retriever or HybridRetriever()
        self.embedder_factory = embedder_factory
        self.generator_factory = generator_factory

    async def _history(self, db: AsyncSession, conversation_id) -> List[HistoryTurn]:
        rows = (await db.execute(
            select(Message.role, Message.content).where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(max(settings.RAG_HISTORY_MAX_MESSAGES, 2))
        )).all()
        return [HistoryTurn(role=r, content=c) for r, c in reversed(rows) if r in ("user", "assistant")]

    async def ask(self, db: AsyncSession, repository: Repository, conversation: Conversation, question: str,
                  filters: Optional[RetrievalFilters] = None) -> ChatTurnResult:
        if not settings.GEMINI_API_KEY:
            raise GenerationConfigurationError("GEMINI_API_KEY is not configured")
        started = time.perf_counter()
        asked_at = datetime.now(timezone.utc)
        history = await self._history(db, conversation.id)
        previous_question = next((t.content for t in reversed(history) if t.role == "user"), None)
        analysis = analyze_query(question, previous_question)

        query_vector, vector_status = None, "ok"
        try:
            query_vector = await self.embedder_factory().embed_query(analysis.retrieval_text)
        except EmbeddingError as exc:
            vector_status = "unavailable"
            logger.warning("Query embedding failed, continuing with keyword retrieval: %s", type(exc).__name__)

        retrieval = await self.retriever.retrieve(db, repository.id, analysis, query_vector, filters,
                                                  vector_status=vector_status)
        context = assemble_context(retrieval.chunks)
        commit_sha = repository.last_indexed_commit
        repo_label = repository.full_name
        conversation_id = conversation.id
        # Release the connection before the (slow) model call.
        await db.commit()

        generation_meta = {}
        if not context.sources:
            validated = insufficient_answer(repo_label)
            generation_meta = {"skipped": "no_relevant_sources"}
        else:
            parsed: ModelAnswer = await self.generator_factory().generate(
                question, context, select_history(history), repo_label, commit_sha)
            validated = validate_answer(parsed, context)
            generation_meta = {
                "model": parsed.model, "finish_reason": parsed.finish_reason, "usage": parsed.usage,
                "invalid_citations_removed": validated.invalid_citations,
                "citation_ranges_adjusted": validated.adjusted_ranges,
            }

        selected = {s.chunk_id for s in context.sources}
        metadata = {
            "evidence": validated.evidence,
            "relevant_files": validated.relevant_files,
            "relationships": validated.relationships or None,
            "query": {
                "intent": analysis.intent, "identifiers": analysis.identifiers,
                "file_references": analysis.file_references, "keywords": analysis.keywords,
                "follow_up": analysis.is_follow_up, "broad": analysis.needs_broad_context,
            },
            "retrieval": retrieval.metadata,
            "context": context.metadata(),
            "sources": summarize_hits([h for h in retrieval.chunks if h.chunk.id in selected]),
            "generation": generation_meta,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }

        conversation = (await db.execute(
            select(Conversation).where(Conversation.id == conversation_id))).scalar_one_or_none()
        if conversation is None:
            # Deleted (e.g. from another tab) during the model call: nothing to attach to.
            logger.info("Conversation %s was deleted while answering; answer discarded", conversation_id)
            raise ConversationDeletedError(str(conversation_id))
        user_message = Message(conversation_id=conversation_id, role="user", content=question,
                               created_at=asked_at, updated_at=asked_at)
        answered_at = max(datetime.now(timezone.utc), asked_at + timedelta(microseconds=1))
        assistant_message = Message(
            conversation_id=conversation_id, role="assistant", content=validated.answer,
            citations=[c.as_dict() for c in validated.citations], retrieval_metadata=metadata,
            commit_sha=commit_sha, created_at=answered_at, updated_at=answered_at,
        )
        db.add_all([user_message, assistant_message])
        if conversation.title == DEFAULT_TITLE and previous_question is None:
            conversation.title = title_from_question(question)
        conversation.updated_at = answered_at
        await db.commit()
        logger.info("Chat answer conversation=%s sources=%d citations=%d evidence=%s latency_ms=%d",
                    conversation_id, len(context.sources), len(validated.citations), validated.evidence,
                    metadata["latency_ms"])
        return ChatTurnResult(user_message=user_message, assistant_message=assistant_message,
                              conversation=conversation)
