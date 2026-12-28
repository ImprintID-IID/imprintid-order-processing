"""Facts that reports count, kept on the order instead of worked out each time."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("pages", sa.Integer(), server_default="0", nullable=False))
    op.add_column("orders", sa.Column("reviewed", sa.Boolean(), server_default="false", nullable=False))
    op.execute("update orders set pages = coalesce((extraction ->> 'pages')::int, 0) where extraction is not null")
    op.execute(
        "update orders set reviewed = true where id in (select order_id from order_events where to_status = 'needs_review')"
    )
    op.create_index(
        "ix_order_events_answers", "order_events", ["at"],
        postgresql_where=sa.text("from_status = 'needs_review' and actor_id is not null"),
        postgresql_include=["actor_id", "order_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_order_events_answers", "order_events")
    op.drop_column("orders", "reviewed")
    op.drop_column("orders", "pages")
