from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base


class ResponsibilityRule(Base):
    """Sec-team confirmed platform-team images of one StackRox deployment (ADR 0013).

    Identity (cluster, namespace, deployment id) is immutable. ``repositories`` is a
    sorted, distinct, non-empty list of exact ``registry/path`` values. The responsibility
    type is always the platform team, so it is not stored.
    """

    __tablename__ = "responsibility_rules"
    __table_args__ = (
        UniqueConstraint(
            "cluster_name",
            "namespace",
            "deployment_id",
            name="uq_responsibility_rules_deployment",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    cluster_name: Mapped[str] = mapped_column(String(255), nullable=False)
    namespace: Mapped[str] = mapped_column(String(255), nullable=False)
    deployment_id: Mapped[str] = mapped_column(String(64), nullable=False)
    deployment_name: Mapped[str] = mapped_column(String(255), nullable=False)
    repositories: Mapped[list[str]] = mapped_column(JSONB().with_variant(JSON(), "sqlite"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Deleting a user must never delete a confirmed rule.
    created_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by])  # type: ignore[name-defined]
