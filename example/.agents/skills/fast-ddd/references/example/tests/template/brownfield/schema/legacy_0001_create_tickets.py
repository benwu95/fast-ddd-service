from alembic import op

revision = "legacy_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA billing")
    op.execute(
        "CREATE TABLE ticket.ticket_type"
        " (code text CONSTRAINT pk_ticket_type PRIMARY KEY, label text NOT NULL)"
    )
    op.execute("CREATE SEQUENCE ticket.ticket_batch_seq")
    op.execute(
        """
        CREATE TABLE ticket.ticket (
            id bigint CONSTRAINT pk_ticket PRIMARY KEY,
            type_code text NOT NULL
                CONSTRAINT fk_ticket_type_code REFERENCES ticket.ticket_type (code),
            number serial NOT NULL,
            batch_no integer NOT NULL DEFAULT nextval('ticket.ticket_batch_seq'),
            amount numeric(12, 2) NOT NULL,
            amount_with_tax numeric(12, 2) GENERATED ALWAYS AS (round(amount * 1.05, 2)) STORED,
            legacy_flag boolean NOT NULL DEFAULT false,
            created_at timestamp with time zone NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE ticket.ticket_tag (
            ticket_id bigint NOT NULL
                CONSTRAINT fk_ticket_tag_ticket_id REFERENCES ticket.ticket (id),
            tag text NOT NULL,
            CONSTRAINT pk_ticket_tag PRIMARY KEY (tag, ticket_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE billing.charge (
            id bigserial CONSTRAINT pk_charge PRIMARY KEY,
            ticket_id bigint NOT NULL
                CONSTRAINT fk_charge_ticket_id REFERENCES ticket.ticket (id),
            amount numeric(12, 2) NOT NULL
        )
        """
    )
    op.execute("CREATE SEQUENCE public.ticket_watcher_seq")
    op.execute(
        """
        CREATE TABLE public.ticket_watcher (
            watcher text NOT NULL,
            ticket_id bigint NOT NULL
                CONSTRAINT fk_ticket_watcher_ticket_id REFERENCES ticket.ticket (id),
            position integer NOT NULL DEFAULT nextval('public.ticket_watcher_seq'),
            CONSTRAINT pk_ticket_watcher PRIMARY KEY (watcher, ticket_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE public.ticket_watcher")
    op.execute("DROP SEQUENCE public.ticket_watcher_seq")
    op.execute("DROP TABLE billing.charge")
    op.execute("DROP TABLE ticket.ticket_tag")
    op.execute("DROP TABLE ticket.ticket")
    op.execute("DROP SEQUENCE ticket.ticket_batch_seq")
    op.execute("DROP TABLE ticket.ticket_type")
    op.execute("DROP SCHEMA billing")
