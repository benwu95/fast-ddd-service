from alembic import op

revision = "process_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE public.process_data (id integer PRIMARY KEY, value text NOT NULL)")
    op.execute("INSERT INTO public.process_data VALUES (1, 'process')")


def downgrade() -> None:
    op.execute("DROP TABLE public.process_data")
