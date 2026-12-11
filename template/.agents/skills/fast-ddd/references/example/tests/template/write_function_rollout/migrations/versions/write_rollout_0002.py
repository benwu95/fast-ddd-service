from alembic import op

revision = "write_rollout_0002"
down_revision = "write_rollout_0001"

_SIGNATURE = "write_rollout.adjust_stock(integer, integer, bigint)"


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION write_rollout.adjust_stock(p_tenant integer, p_item integer, p_delta bigint)
        RETURNS TABLE (quantity bigint, revision integer, marker integer)
        LANGUAGE plpgsql SECURITY INVOKER VOLATILE
        SET search_path = pg_catalog AS $$
        BEGIN
            UPDATE write_rollout.stock AS s
            SET quantity = s.quantity + p_delta
            WHERE s.tenant_id = p_tenant AND s.item_id = p_item
            RETURNING s.quantity, s.revision INTO quantity, revision;
            IF NOT FOUND THEN
                RETURN;
            END IF;

            SELECT m.epoch INTO STRICT marker
            FROM write_rollout.marker AS m WHERE m.tenant_id = p_tenant;
            RETURN NEXT;
        END;
        $$
        """)
    op.execute(f"REVOKE EXECUTE ON FUNCTION {_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_SIGNATURE} TO rollout_runtime")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_SIGNATURE}")
