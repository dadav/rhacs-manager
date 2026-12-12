import enum
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, Date, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base

NAMESPACE_RESPONSIBILITY = "namespace"


class RemediationStatus(str, enum.Enum):
    open = "open"
    in_progress = "in_progress"
    resolved = "resolved"
    verified = "verified"
    wont_fix = "wont_fix"


class Remediation(Base):
    __tablename__ = "remediations"
    __table_args__ = (
        UniqueConstraint(
            "cve_id",
            "namespace",
            "cluster_name",
            "responsibility_key",
            name="uq_remediation_cve_ns_cluster_responsibility",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    cve_id: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    namespace: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    cluster_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # "namespace" (the owning team) or "rule:<responsibility_rules.id>" (platform team).
    # Immutable after create; deleting a rule never rewrites historical rows.
    responsibility_key: Mapped[str] = mapped_column(
        String(64), nullable=False, default=NAMESPACE_RESPONSIBILITY, server_default=NAMESPACE_RESPONSIBILITY
    )
    status: Mapped[RemediationStatus] = mapped_column(
        SQLEnum(RemediationStatus),
        nullable=False,
        default=RemediationStatus.open,
    )
    assigned_to: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    resolved_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    wont_fix_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    assignee: Mapped["User"] = relationship("User", foreign_keys=[assigned_to])  # type: ignore[name-defined]
    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by])  # type: ignore[name-defined]
    resolver: Mapped["User"] = relationship("User", foreign_keys=[resolved_by])  # type: ignore[name-defined]


def overdue_remediation_filters(today: date) -> tuple[ColumnElement[bool], ...]:
    """WHERE conditions of "overdue": target date passed, still open or in progress."""
    return (
        Remediation.target_date.is_not(None),
        Remediation.target_date < today,
        Remediation.status.in_([RemediationStatus.open, RemediationStatus.in_progress]),
    )
