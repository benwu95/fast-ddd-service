from alembic import op

revision = "write_rollout_0001"
down_revision = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE write_rollout.marker (
            tenant_id integer PRIMARY KEY,
            epoch integer NOT NULL
        )
        """)
    op.execute("""
        CREATE TABLE write_rollout.stock (
            tenant_id integer NOT NULL REFERENCES write_rollout.marker (tenant_id),
            item_id integer NOT NULL,
            quantity bigint NOT NULL CONSTRAINT stock_nonnegative CHECK (quantity >= 0),
            revision integer NOT NULL DEFAULT 0,
            PRIMARY KEY (tenant_id, item_id),
            CONSTRAINT stock_tenant_quantity_key UNIQUE (tenant_id, quantity)
                DEFERRABLE INITIALLY DEFERRED
        )
        """)
    op.execute("""
        CREATE TABLE write_rollout.audit (
            tenant_id integer NOT NULL,
            item_id integer NOT NULL,
            revision integer NOT NULL,
            quantity bigint NOT NULL,
            PRIMARY KEY (tenant_id, item_id, revision)
        )
        """)
    op.execute("""
        CREATE FUNCTION write_rollout.audit_stock_update() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            NEW.revision := OLD.revision + 1;
            INSERT INTO write_rollout.audit (tenant_id, item_id, revision, quantity)
            VALUES (NEW.tenant_id, NEW.item_id, NEW.revision, NEW.quantity);
            RETURN NEW;
        END;
        $$
        """)
    op.execute("""
        CREATE TRIGGER audit_stock_update BEFORE UPDATE ON write_rollout.stock
        FOR EACH ROW EXECUTE FUNCTION write_rollout.audit_stock_update()
        """)
    op.execute("INSERT INTO write_rollout.marker (tenant_id, epoch) VALUES (1, 100), (2, 900)")
    op.execute("""
        INSERT INTO write_rollout.stock (tenant_id, item_id, quantity)
        VALUES (1, 1, 10), (1, 2, 20), (2, 1, 90), (2, 3, 100)
        """)
    op.execute("GRANT USAGE ON SCHEMA write_rollout TO rollout_legacy, rollout_runtime")
    op.execute("""
        GRANT SELECT ON write_rollout.stock, write_rollout.marker
        TO rollout_legacy, rollout_runtime
        """)
    op.execute("GRANT UPDATE (quantity) ON write_rollout.stock TO rollout_legacy, rollout_runtime")
    op.execute("GRANT INSERT ON write_rollout.audit TO rollout_legacy, rollout_runtime")


def downgrade() -> None:
    raise RuntimeError("write_rollout_0001 is the legacy rollback floor")
