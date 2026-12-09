import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import settings


class CitationSchema(BaseModel):
    """A citation resolved by the backend from a retrieved, persisted code chunk."""

    source_id: str
    chunk_id: str
    file_path: str
    start_line: int
    end_line: int
    chunk_start_line: int
    chunk_end_line: int
    symbol: Optional[str] = None
    symbol_type: Optional[str] = None
    commit_sha: Optional[str] = None
    snippet: str = ""
    note: str = ""


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    role: str
    content: str
    citations: List[CitationSchema] = Field(default_factory=list)
    commit_sha: Optional[str] = None
    evidence: Optional[str] = None
    relevant_files: List[str] = Field(default_factory=list)
    relationships: Optional[str] = None
    retrieval: Optional[Dict[str, Any]] = None
    created_at: datetime

    @classmethod
    def from_message(cls, message, include_retrieval: bool = True) -> "MessageResponse":
        meta = message.retrieval_metadata or {}
        return cls(
            id=message.id, conversation_id=message.conversation_id, role=message.role, content=message.content,
            citations=message.citations or [], commit_sha=message.commit_sha,
            evidence=meta.get("evidence"), relevant_files=meta.get("relevant_files") or [],
            relationships=meta.get("relationships"),
            retrieval={k: meta.get(k) for k in ("query", "retrieval", "context", "sources", "generation",
                                                 "latency_ms")} if meta and include_retrieval else None,
            created_at=message.created_at,
        )


class ConversationCreate(BaseModel):
    title: Optional[str] = Field(None, max_length=255)

    @field_validator("title")
    @classmethod
    def clean_title(cls, v: Optional[str]) -> Optional[str]:
        v = " ".join(v.split()) if v else None
        return v or None


class ConversationUpdate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)

    @field_validator("title")
    @classmethod
    def clean_title(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Title must not be blank")
        return v


class ConversationSummary(BaseModel):
    id: uuid.UUID
    repository_id: uuid.UUID
    title: str
    message_count: int = 0
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationSummary):
    repository_full_name: str
    messages: List[MessageResponse] = Field(default_factory=list)


class SendMessageRequest(BaseModel):
    content: str = Field(..., min_length=1)
    path_prefix: Optional[str] = Field(None, max_length=512, description="Only retrieve code under this path")
    symbol_types: Optional[List[str]] = Field(None, max_length=10, description="Only retrieve these chunk types")

    @field_validator("content")
    @classmethod
    def clean_content(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Message must not be blank")
        if len(v) > settings.RAG_MAX_QUESTION_CHARS:
            raise ValueError(f"Message must be at most {settings.RAG_MAX_QUESTION_CHARS} characters")
        return v

    @field_validator("path_prefix")
    @classmethod
    def clean_prefix(cls, v: Optional[str]) -> Optional[str]:
        v = (v or "").strip().lstrip("/")
        if ".." in v.split("/"):
            raise ValueError("path_prefix must not contain '..'")
        return v or None

    @field_validator("symbol_types")
    @classmethod
    def clean_types(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if not v:
            return None
        cleaned = [t.strip() for t in v if t and t.strip()]
        if any(len(t) > 50 or not t.replace("_", "").isalnum() for t in cleaned):
            raise ValueError("symbol_types must be simple names such as function or class")
        return cleaned or None


class ChatTurnResponse(BaseModel):
    conversation: ConversationSummary
    user_message: MessageResponse
    assistant_message: MessageResponse


class SourceChunkRange(BaseModel):
    chunk_id: uuid.UUID
    start_line: int
    end_line: int
    symbol: Optional[str] = None
    chunk_type: str


class SourceFileResponse(BaseModel):
    """A file's indexed source rebuilt from its chunks.

    Chunks are exact, non-overlapping slices that cover every non-whitespace byte of
    the file, so the text is the indexed file with whitespace-only gaps restored as
    blank lines; line numbers match the file at ``commit_sha``.
    """

    file_id: uuid.UUID
    file_path: str
    language: str
    commit_sha: Optional[str] = None
    line_count: int
    content: str
    chunks: List[SourceChunkRange]
