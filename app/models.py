from datetime import datetime, timezone
from sqlalchemy import String, Text, Boolean, DateTime
from sqlalchemy.orm import Mapped, mapped_column
from .database import Base
from sqlalchemy import Integer

class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    sender_instagram: Mapped[str | None] = mapped_column(String(80), nullable=True)
    receipt_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    reply: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_favorite: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class LoginAttempt(Base):
    __tablename__ = "login_attempts"

    ip_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    window_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    blocked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

class MessageRateLimit(Base):
    __tablename__ = "message_rate_limits"

    ip_hash: Mapped[str] = mapped_column(
        String(64),
        primary_key=True
    )

    message_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False
    )

    window_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )