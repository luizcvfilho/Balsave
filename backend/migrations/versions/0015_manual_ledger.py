"""Store manual account reference dates, card billing, and paired transfers."""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE balsave.accounts
            ADD COLUMN opening_balance_on date,
            ADD COLUMN closing_day smallint,
            ADD COLUMN due_day smallint,
            ADD COLUMN payment_account_id uuid,
            ADD CONSTRAINT accounts_billing_days_valid CHECK (
                (closing_day IS NULL AND due_day IS NULL) OR
                (kind = 'credit_card' AND closing_day IS NOT NULL AND due_day IS NOT NULL
                    AND closing_day BETWEEN 1 AND 31 AND due_day BETWEEN 1 AND 31)
            ),
            ADD CONSTRAINT accounts_payment_kind CHECK (
                payment_account_id IS NULL OR (kind = 'credit_card' AND payment_account_id <> id)
            ),
            ADD CONSTRAINT accounts_payment_owner_fkey FOREIGN KEY (user_id, payment_account_id)
                REFERENCES balsave.accounts (user_id, id);

        ALTER TABLE balsave.transactions
            ADD COLUMN manual_counterpart_of uuid,
            ADD COLUMN invoice_due_on date,
            ADD CONSTRAINT transactions_manual_counterpart_key UNIQUE (user_id, manual_counterpart_of),
            ADD CONSTRAINT transactions_manual_counterpart_valid CHECK (
                manual_counterpart_of IS NULL OR (manual_counterpart_of <> id AND external_id IS NULL
                    AND kind = 'transfer' AND direction = 'credit')
            ),
            ADD CONSTRAINT transactions_manual_counterpart_fkey FOREIGN KEY (user_id, manual_counterpart_of)
                REFERENCES balsave.transactions (user_id, id),
            ADD CONSTRAINT transactions_invoice_due_valid CHECK (
                invoice_due_on IS NULL OR (external_id IS NULL AND kind = 'expense' AND invoice_due_on >= occurred_on)
            );

        CREATE INDEX transactions_account_date_idx ON balsave.transactions (user_id, account_id, occurred_on);
    """)


def downgrade() -> None:
    op.execute("""
        DROP INDEX balsave.transactions_account_date_idx;
        ALTER TABLE balsave.transactions DROP COLUMN manual_counterpart_of, DROP COLUMN invoice_due_on;
        ALTER TABLE balsave.accounts DROP COLUMN opening_balance_on, DROP COLUMN closing_day,
            DROP COLUMN due_day, DROP COLUMN payment_account_id;
    """)
