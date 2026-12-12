from alembic import op

revision = "seed_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE public.seed_data (id integer PRIMARY KEY, value text NOT NULL)")
    op.execute("INSERT INTO public.seed_data VALUES (1, 'seed')")


def downgrade() -> None:
    op.execute("DROP TABLE public.seed_data")
