import uuid
from typing import Any, List, Optional
from sqlalchemy import ForeignKey, Index, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base
from app.models.base import GUID, TimestampMixin


class Conversation(Base, TimestampMixin):
    """A user's chat about one repository. Never visible to other users."""

    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(
        GUID(), primary_key=True, default=uuid.uuid4
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("repositories.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), default="New Conversation", nullable=False)

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository", back_populates="conversations")
    user: Mapped["User"] = relationship("User", back_populates="conversations")
    messages: Mapped[List["Message"]] = relationship(
        "Message", back_populates="conversation", cascade="all, delete-orphan", order_by="Message.created_at"
    )

    __table_args__ = (
        Index("ix_conversations_repo_user", "repository_id", "user_id"),
        Index("ix_conversations_user_repo_updated", "user_id", "repository_id", "updated_at"),
    )


class Message(Base, TimestampMixin):
    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(
        GUID(), primary_key=True, default=uuid.uuid4
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("conversations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    role: Mapped[str] = mapped_column(String(50), nullable=False)  # user, assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)

    # Validated citations (assistant messages): see app.rag.generation.Citation. Every
    # entry was resolved by the backend from a retrieved, persisted chunk.
    citations: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    # How the answer was produced: query analysis, retrieval counts/scores per signal,
    # context budget usage, model, evidence level. Never contains source code.
    retrieval_metadata: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    # Indexed commit the answer was grounded in (assistant messages).
    commit_sha: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # Relationships
    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="messages")

    __table_args__ = (
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
    )
