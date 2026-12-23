"""a role and a session epoch on accounts, and tables for server settings and their secrets

Every account becomes a member; the app chooses the owner when it starts.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-23 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None

USER_COLUMNS = ("role", "session_epoch", "created_at")
TABLES = ("server_settings", "server_secrets")


def upgrade():
    inspector = sa.inspect(op.get_bind())

    # With these defaults the previous version of the app can still create accounts on this schema:
    # it does not know the columns and leaves them out.
    columns = (
        sa.Column("role", sa.String(), nullable=False, server_default="member"),
        sa.Column("session_epoch", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    existing = {c["name"] for c in inspector.get_columns("users")}
    for column in columns:
        if column.name not in existing:
            op.add_column("users", column)

    # create_all() may have made these tables already.
    if not inspector.has_table("server_settings"):
        op.create_table(
            "server_settings",
            sa.Column("key", sa.String(), primary_key=True),
            sa.Column("value", sa.JSON(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("updated_by", sa.String(), nullable=True),
        )
    if not inspector.has_table("server_secrets"):
        op.create_table(
            "server_secrets",
            sa.Column("name", sa.String(), primary_key=True),
            sa.Column("ciphertext", sa.Text(), nullable=False),
            sa.Column("host", sa.String(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )


def downgrade():
    """Drops the saved settings and keys, and who the owner is."""
    for name in TABLES:
        op.drop_table(name)
    for name in USER_COLUMNS:
        op.drop_column("users", name)
