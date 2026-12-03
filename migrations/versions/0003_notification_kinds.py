"""Allow a confirmation and reminder for the same appointment version."""

from alembic import op
import sqlalchemy as sa

revision = "0003_notification_kinds"
down_revision = "0002_confirmations"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("confirmation_outbox", sa.Column("kind", sa.String(16), nullable=False, server_default="confirmation"))
    op.drop_constraint("uq_confirmation_outbox_appointment_id", "confirmation_outbox", type_="unique")
    op.create_unique_constraint("uq_confirmation_outbox_event", "confirmation_outbox", ["appointment_id", "version", "kind"])
    op.create_check_constraint("ck_confirmation_outbox_kind", "confirmation_outbox", "kind IN ('confirmation', 'reminder')")


def downgrade():
    # Preserve confirmation history. Downgrading explicitly removes reminder work.
    op.execute("DELETE FROM confirmation_outbox WHERE kind = 'reminder'")
    op.drop_constraint("ck_confirmation_outbox_kind", "confirmation_outbox", type_="check")
    op.drop_constraint("uq_confirmation_outbox_event", "confirmation_outbox", type_="unique")
    op.drop_column("confirmation_outbox", "kind")
    op.create_unique_constraint("uq_confirmation_outbox_appointment_id", "confirmation_outbox", ["appointment_id", "version"])
