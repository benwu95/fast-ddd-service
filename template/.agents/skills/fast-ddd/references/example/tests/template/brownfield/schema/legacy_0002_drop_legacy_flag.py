from alembic import op

revision = "legacy_0002"
down_revision = "legacy_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE ticket.ticket_type ADD CONSTRAINT uq_ticket_type_code UNIQUE (code)")
    op.execute("ALTER TABLE ticket.ticket DROP COLUMN legacy_flag")


def downgrade() -> None:
    raise RuntimeError("legacy_0002 dropped ticket.legacy_flag and cannot be downgraded")
