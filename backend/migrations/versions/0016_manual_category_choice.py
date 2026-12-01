"""Remember an explicit choice to leave a manual expense uncategorized."""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE balsave.transactions ADD COLUMN category_unclassified boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE balsave.transactions DROP COLUMN category_unclassified")
