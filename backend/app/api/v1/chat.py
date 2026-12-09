"""AI Codebase Chat APIs.

Every endpoint requires sign-in. Repositories must belong to one of the user's GitHub
App installations and conversations must belong to the user *and* to a repository the
user still owns; anything else is reported as 404 so ids of other users' data are not
confirmed. Retrieval is always restricted to the conversation's repository.
"""

import logging
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.auth import require_current_user
from app.api.v1.repositories import get_owned_repository
from app.core.rate_limit import chat_rate_limiter
from app.database.session import get_async_db
from app.models import CodeChunk, Conversation, GitHubInstallation, IndexedFile, Message, Repository, User
from app.rag.chat import DEFAULT_TITLE, ChatService, ConversationDeletedError
from app.rag.generation import GenerationError
from app.rag.retrieval import RetrievalFilters
from app.schemas.chat import (
    ChatTurnResponse,
    ConversationCreate,
    ConversationDetail,
    ConversationSummary,
    ConversationUpdate,
    MessageResponse,
    SendMessageRequest,
    SourceChunkRange,
    SourceFileResponse,
)

logger = logging.getLogger(__name__)

repository_router = APIRouter(prefix="/repositories", tags=["Chat"], dependencies=[Depends(require_current_user)])
conversation_router = APIRouter(prefix="/conversations", tags=["Chat"], dependencies=[Depends(require_current_user)])


def get_chat_service() -> ChatService:
    return ChatService()


async def get_owned_conversation(db: AsyncSession, user: User, conversation_id: uuid.UUID) -> Conversation:
    conversation = (await db.execute(
        select(Conversation)
        .join(Repository, Repository.id == Conversation.repository_id)
        .join(GitHubInstallation, GitHubInstallation.id == Repository.installation_id)
        .where(Conversation.id == conversation_id, Conversation.user_id == user.id,
               GitHubInstallation.user_id == user.id)
    )).scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conversation


async def ensure_indexed(db: AsyncSession, repo: Repository) -> None:
    has_chunks = (await db.execute(
        select(CodeChunk.id).where(CodeChunk.repository_id == repo.id).limit(1)
    )).first() is not None
    if not has_chunks:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="This repository has not been indexed yet. Index it before asking questions.")


async def _message_counts(db: AsyncSession, ids: List[uuid.UUID]) -> dict:
    if not ids:
        return {}
    rows = await db.execute(
        select(Message.conversation_id, func.count()).where(Message.conversation_id.in_(ids))
        .group_by(Message.conversation_id)
    )
    return {cid: n for cid, n in rows.all()}


def _summary(conversation: Conversation, count: int) -> ConversationSummary:
    return ConversationSummary(id=conversation.id, repository_id=conversation.repository_id,
                               title=conversation.title, message_count=count,
                               created_at=conversation.created_at, updated_at=conversation.updated_at)


# ------------------------------------------------------------------ conversations

@repository_router.post("/{repo_id}/conversations", response_model=ConversationSummary,
                        status_code=status.HTTP_201_CREATED, summary="Start a conversation about a repository")
async def create_conversation(
    repo_id: uuid.UUID,
    payload: Optional[ConversationCreate] = None,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    repo = await get_owned_repository(db, current_user, repo_id)
    await ensure_indexed(db, repo)
    conversation = Conversation(repository_id=repo.id, user_id=current_user.id,
                                title=(payload.title if payload and payload.title else DEFAULT_TITLE))
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)
    return _summary(conversation, 0)


@repository_router.get("/{repo_id}/conversations", response_model=List[ConversationSummary],
                       summary="Your conversations about a repository (most recent first)")
async def list_conversations(
    repo_id: uuid.UUID,
    skip: int = Query(0, ge=0, le=10_000),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    repo = await get_owned_repository(db, current_user, repo_id)
    rows = (await db.execute(
        select(Conversation).where(Conversation.repository_id == repo.id, Conversation.user_id == current_user.id)
        .order_by(Conversation.updated_at.desc(), Conversation.id.desc()).offset(skip).limit(limit)
    )).scalars().all()
    counts = await _message_counts(db, [c.id for c in rows])
    return [_summary(c, counts.get(c.id, 0)) for c in rows]


@conversation_router.get("/{conversation_id}", response_model=ConversationDetail,
                         summary="A conversation with its messages")
async def get_conversation(
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    conversation = await get_owned_conversation(db, current_user, conversation_id)
    messages = (await db.execute(
        select(Message).where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at, Message.id)
    )).scalars().all()
    full_name = (await db.execute(
        select(Repository.full_name).where(Repository.id == conversation.repository_id)
    )).scalar_one()
    return ConversationDetail(
        **_summary(conversation, len(messages)).model_dump(), repository_full_name=full_name,
        messages=[MessageResponse.from_message(m) for m in messages],
    )


@conversation_router.patch("/{conversation_id}", response_model=ConversationSummary, summary="Rename a conversation")
async def rename_conversation(
    conversation_id: uuid.UUID,
    payload: ConversationUpdate,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    conversation = await get_owned_conversation(db, current_user, conversation_id)
    conversation.title = payload.title
    await db.commit()
    await db.refresh(conversation)
    counts = await _message_counts(db, [conversation.id])
    return _summary(conversation, counts.get(conversation.id, 0))


@conversation_router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT,
                            summary="Delete a conversation and its messages")
async def delete_conversation(
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    conversation = await get_owned_conversation(db, current_user, conversation_id)
    # Explicit delete so SQLite (no enforced FK cascade) behaves like PostgreSQL.
    for message in (await db.execute(
        select(Message).where(Message.conversation_id == conversation.id)
    )).scalars().all():
        await db.delete(message)
    await db.delete(conversation)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ messages

@conversation_router.get("/{conversation_id}/messages", response_model=List[MessageResponse],
                         summary="Messages of a conversation (oldest first)")
async def list_messages(
    conversation_id: uuid.UUID,
    skip: int = Query(0, ge=0, le=100_000),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    conversation = await get_owned_conversation(db, current_user, conversation_id)
    rows = (await db.execute(
        select(Message).where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at, Message.id).offset(skip).limit(limit)
    )).scalars().all()
    return [MessageResponse.from_message(m) for m in rows]


@conversation_router.post("/{conversation_id}/messages", response_model=ChatTurnResponse,
                          status_code=status.HTTP_201_CREATED,
                          summary="Ask a question; returns the grounded, cited answer")
async def send_message(
    conversation_id: uuid.UUID,
    payload: SendMessageRequest,
    response: Response,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
    chat: ChatService = Depends(get_chat_service),
):
    conversation = await get_owned_conversation(db, current_user, conversation_id)
    repo = await get_owned_repository(db, current_user, conversation.repository_id)
    await ensure_indexed(db, repo)

    limit = await chat_rate_limiter.hit(str(current_user.id))
    if not limit.allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="Too many questions. Please wait a moment before asking again.",
                            headers={"Retry-After": str(limit.retry_after)})

    filters = RetrievalFilters(path_prefix=payload.path_prefix, symbol_types=payload.symbol_types)
    try:
        result = await chat.ask(db, repo, conversation, payload.content, filters)
    except GenerationError as exc:
        await db.rollback()
        logger.warning("Chat generation failed (%s): %s", type(exc).__name__, exc)
        headers = {"Retry-After": "30"} if exc.status_code == 429 else None
        raise HTTPException(status_code=exc.status_code, detail=exc.user_message, headers=headers)
    except ConversationDeletedError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

    counts = await _message_counts(db, [result.conversation.id])
    return ChatTurnResponse(
        conversation=_summary(result.conversation, counts.get(result.conversation.id, 0)),
        user_message=MessageResponse.from_message(result.user_message),
        assistant_message=MessageResponse.from_message(result.assistant_message),
    )


# ------------------------------------------------------------------ cited source

def rebuild_file(chunks: List[CodeChunk]) -> str:
    """Reassemble a file from its chunks; whitespace-only gaps become blank lines."""
    lines: List[str] = []
    for chunk in sorted(chunks, key=lambda c: (c.start_byte, c.start_line)):
        parts = chunk.content.split("\n")
        if len(parts) > 1 and parts[-1] == "":
            parts = parts[:-1]
        index = chunk.start_line - 1
        while len(lines) < index:
            lines.append("")
        if len(lines) > index:  # chunk starts mid-line (split overlong line)
            lines[index] += parts[0]
            parts = parts[1:]
        lines.extend(parts)
    return "\n".join(lines)


@repository_router.get("/{repo_id}/index/source", response_model=SourceFileResponse,
                       summary="Indexed source of one file (for citation viewing)")
async def indexed_source(
    repo_id: uuid.UUID,
    path: str = Query(..., min_length=1, max_length=1024),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(require_current_user),
):
    repo = await get_owned_repository(db, current_user, repo_id)
    file = (await db.execute(
        select(IndexedFile).where(IndexedFile.repository_id == repo.id, IndexedFile.file_path == path,
                                  IndexedFile.skip_reason.is_(None))
    )).scalar_one_or_none()
    if file is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="This file is not in the current index (it may have been deleted or renamed).")
    chunks = (await db.execute(
        select(CodeChunk).where(CodeChunk.file_id == file.id).order_by(CodeChunk.start_byte)
    )).scalars().all()
    content = rebuild_file(list(chunks))
    return SourceFileResponse(
        file_id=file.id, file_path=file.file_path, language=file.language, commit_sha=file.commit_sha,
        line_count=max(file.line_count, content.count("\n") + 1 if content else 0), content=content,
        chunks=[SourceChunkRange(chunk_id=c.id, start_line=c.start_line, end_line=c.end_line,
                                 symbol=c.qualified_name or c.symbol_name, chunk_type=c.symbol_type)
                for c in chunks],
    )
