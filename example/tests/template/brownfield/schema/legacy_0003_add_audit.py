from alembic import op

revision = "legacy_0003"
down_revision = "legacy_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX ix_ticket_created_at ON ticket.ticket (created_at)")
    op.execute(
        "CREATE TABLE billing.legacy_audit"
        " (id bigserial PRIMARY KEY, ticket_id bigint NOT NULL, note text)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE billing.legacy_audit")
    op.execute("DROP INDEX ticket.ix_ticket_created_at")
