from alembic import op

revision = "seed_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE seed.import_batch (id serial PRIMARY KEY, source text NOT NULL)")
    op.execute("INSERT INTO seed.import_batch (source) VALUES ('ticket_types')")
    op.execute(
        "INSERT INTO ticket.ticket_type (code, label) VALUES ('bug', 'Bug'), ('task', 'Task')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM ticket.ticket_type WHERE code IN ('bug', 'task')")
    op.execute("DROP TABLE seed.import_batch")
