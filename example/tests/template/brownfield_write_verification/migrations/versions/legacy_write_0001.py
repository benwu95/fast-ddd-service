from alembic import op

revision = "legacy_write_0001"
down_revision = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA legacy_write")
    op.execute("""
        CREATE TABLE legacy_write.inventory (
            tenant_id integer NOT NULL,
            item_id integer NOT NULL,
            owner_id integer NOT NULL,
            writable boolean NOT NULL DEFAULT true,
            quantity integer NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (tenant_id, item_id)
        )
        """)
    op.execute("""
        CREATE TABLE legacy_write.ledger (
            tenant_id integer NOT NULL,
            request_id text NOT NULL,
            item_id integer NOT NULL,
            writer text NOT NULL,
            CONSTRAINT ledger_tenant_request_key UNIQUE (tenant_id, request_id)
        )
        """)
    op.execute("""
        CREATE FUNCTION legacy_write.normalize_insert() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.quantity := greatest(NEW.quantity, 0);
            RETURN NEW;
        END;
        $$
        """)
    op.execute("""
        CREATE TRIGGER normalize_inventory_insert BEFORE INSERT ON legacy_write.inventory
        FOR EACH ROW EXECUTE FUNCTION legacy_write.normalize_insert()
        """)


def downgrade() -> None:
    op.execute("DROP TABLE legacy_write.ledger")
    op.execute("DROP TABLE legacy_write.inventory")
    op.execute("DROP FUNCTION legacy_write.normalize_insert()")
    op.execute("DROP SCHEMA legacy_write")
