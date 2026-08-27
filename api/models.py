import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Integer, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, mapped_column


class Base(DeclarativeBase):
    pass


class Guideline(Base):
    __tablename__ = "guideline"

    uuid = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = mapped_column(Text, nullable=False)
    procedure_codes = mapped_column(Text, nullable=False, default="")
    content = mapped_column(Text, nullable=False, default="")
    is_archived = mapped_column(Boolean, nullable=False, default=False, index=True)
    created_at = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


class MatchLog(Base):
    __tablename__ = "match_log"

    id = mapped_column(Integer, primary_key=True, autoincrement=True)
    guideline_uuid = mapped_column(UUID(as_uuid=True), nullable=False)
    code = mapped_column(Text, nullable=False)
    matched_at = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
