"""Accounts closed for good. The row stays, so names and history stay complete."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

NAME = "ck_users_status"


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), "users", type_="check")
    op.create_check_constraint(op.f(NAME), "users", "status in ('pending','active','deactivated','deleted')")


def downgrade() -> None:
    op.execute("update users set status = 'deactivated' where status = 'deleted'")
    op.drop_constraint(op.f(NAME), "users", type_="check")
    op.create_check_constraint(op.f(NAME), "users", "status in ('pending','active','deactivated')")
