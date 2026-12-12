"""Add platform responsibility rules and per-responsibility remediations (ADR 0013).

``responsibility_rules`` stores, per StackRox deployment, the image repositories the
sec team confirmed as platform-team owned. ``remediations.responsibility_key`` is
``namespace`` (owning team) or ``rule:<rule id>`` (platform team); existing rows get
``namespace`` through the server default, so no row is rewritten or consolidated.
The unique constraint widens from (cve, namespace, cluster) to include the key.

Stop the old API and worker before upgrading: old code inserts without the key and
assumes one remediation per pair.

The downgrade refuses to run before changing anything while rules, rule-keyed
remediations or several remediations per (cve, namespace, cluster) exist. Those rows
are never deleted or merged automatically; remove them deliberately first.

Revision ID: 035
Revises: 034
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "035"
down_revision = "034"
branch_labels = None
depends_on = None

_JSON = postgresql.JSONB().with_variant(sa.JSON(), "sqlite")

DOWNGRADE_BLOCKERS_SQL = """
SELECT EXISTS (SELECT 1 FROM responsibility_rules)
    OR EXISTS (SELECT 1 FROM remediations WHERE responsibility_key <> 'namespace')
    OR EXISTS (SELECT 1 FROM remediations GROUP BY cve_id, namespace, cluster_name HAVING count(*) > 1)
"""


def upgrade() -> None:
    op.create_table(
        "responsibility_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True).with_variant(sa.Uuid(), "sqlite"), primary_key=True),
        sa.Column("cluster_name", sa.String(255), nullable=False),
        sa.Column("namespace", sa.String(255), nullable=False),
        sa.Column("deployment_id", sa.String(64), nullable=False),
        sa.Column("deployment_name", sa.String(255), nullable=False),
        sa.Column("repositories", _JSON, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("cluster_name", "namespace", "deployment_id", name="uq_responsibility_rules_deployment"),
    )
    op.add_column(
        "remediations",
        sa.Column("responsibility_key", sa.String(64), nullable=False, server_default="namespace"),
    )
    op.drop_constraint("uq_remediation_cve_ns_cluster", "remediations", type_="unique")
    op.create_unique_constraint(
        "uq_remediation_cve_ns_cluster_responsibility",
        "remediations",
        ["cve_id", "namespace", "cluster_name", "responsibility_key"],
    )


def downgrade() -> None:
    blocked = op.get_bind().execute(sa.text(DOWNGRADE_BLOCKERS_SQL)).scalar()
    if blocked:
        raise RuntimeError(
            "Downgrade of 035 refused: responsibility rules, platform remediations or several "
            "remediations per (cve, namespace, cluster) still exist. Remove them deliberately first; "
            "the migration never deletes or merges rows."
        )
    op.drop_constraint("uq_remediation_cve_ns_cluster_responsibility", "remediations", type_="unique")
    op.create_unique_constraint(
        "uq_remediation_cve_ns_cluster",
        "remediations",
        ["cve_id", "namespace", "cluster_name"],
    )
    op.drop_column("remediations", "responsibility_key")
    op.drop_table("responsibility_rules")
