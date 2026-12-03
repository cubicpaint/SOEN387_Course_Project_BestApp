"""Store optional booking notes while preserving existing appointments."""

from alembic import op
import sqlalchemy as sa

revision = "0004_booking_notes"
down_revision = "0003_notification_kinds"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("appointments", sa.Column("notes", sa.Text(), nullable=False, server_default=""))
    op.create_check_constraint(op.f("ck_appointments_notes_length"), "appointments", "char_length(notes) <= 500")


def downgrade():
    op.drop_constraint(op.f("ck_appointments_notes_length"), "appointments", type_="check")
    op.drop_column("appointments", "notes")
