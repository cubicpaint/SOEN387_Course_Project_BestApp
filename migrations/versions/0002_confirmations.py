"""Add durable booking confirmation intents."""

from alembic import op

revision = "0002_confirmations"
down_revision = "0001_core"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE confirmation_outbox (
    id VARCHAR(36) NOT NULL,
    appointment_id VARCHAR(64) NOT NULL,
    version INTEGER NOT NULL,
    starts_at TIMESTAMP WITH TIME ZONE NOT NULL,
    recipient VARCHAR(254) NOT NULL,
    message VARCHAR NOT NULL,
    sender VARCHAR,
    correlation_id VARCHAR(36) NOT NULL,
    state VARCHAR(16) NOT NULL,
    attempts INTEGER NOT NULL,
    due_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    first_attempt TIMESTAMP WITH TIME ZONE,
    claim VARCHAR(36),
    ambiguous BOOLEAN NOT NULL,
    obsolete BOOLEAN NOT NULL,
    provider_id VARCHAR,
    payload VARCHAR,
    CONSTRAINT pk_confirmation_outbox PRIMARY KEY (id),
    CONSTRAINT uq_confirmation_outbox_appointment_id UNIQUE (appointment_id, version),
    CONSTRAINT fk_confirmation_outbox_appointment_id_appointments FOREIGN KEY(appointment_id) REFERENCES appointments (id) ON DELETE CASCADE
)""")
    op.execute("CREATE INDEX ix_confirmation_due ON confirmation_outbox (state, due_at)")


def downgrade():
    op.drop_table("confirmation_outbox")
