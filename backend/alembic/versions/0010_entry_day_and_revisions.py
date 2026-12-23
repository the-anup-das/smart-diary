"""the writer's local day and a version on entries, earlier versions, and one live entry per day

Everything here runs in the one transaction Alembic opens on PostgreSQL, so a failure at any step leaves the
database as it was. Keep it that way: no CONCURRENTLY and no commits.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-23 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

from entry_migration import backfill_entry_days, dedupe_live_entries, diary_timezone

# revision identifiers, used by Alembic.
revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None

COLUMNS = {"entry_day": sa.String(10), "version": sa.Integer()}

# The current UTC date. With this default and the one for version, the previous version of the app can
# still save on this schema: it does not know the two columns and leaves them out.
UTC_DAY = {
    "postgresql": "to_char(timezone('utc', now()), 'YYYY-MM-DD')",
    "sqlite": "(strftime('%Y-%m-%d', 'now'))",
}


def _create_index_if_missing(name, table, columns, **options):
    if name not in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}:
        op.create_index(name, table, columns, **options)


def upgrade():
    zone = diary_timezone()  # first, so that a mistyped name stops the upgrade before it changes anything
    conn = op.get_bind()

    existing = {c["name"] for c in sa.inspect(conn).get_columns("journal_entries")}
    for name, column_type in COLUMNS.items():
        if name not in existing:
            op.add_column("journal_entries", sa.Column(name, column_type, nullable=True))

    # create_all() may have made this table already.
    if not sa.inspect(conn).has_table("entry_revisions"):
        op.create_table(
            "entry_revisions",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("entry_id", sa.String(), sa.ForeignKey("journal_entries.id", ondelete="CASCADE"), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("reason", sa.String(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
    _create_index_if_missing("ix_entry_revisions_entry_id", "entry_revisions", ["entry_id"])

    dated = backfill_entry_days(conn, zone)
    merged = dedupe_live_entries(conn)

    nullable = {c["name"] for c in sa.inspect(conn).get_columns("journal_entries") if c["nullable"]}
    if nullable & COLUMNS.keys():
        # The defaults come after the backfill, or old entries would get today's date.
        defaults = {"entry_day": sa.text(UTC_DAY[conn.dialect.name]), "version": sa.text("1")}
        # A plain ALTER on PostgreSQL; SQLite has to rebuild the table.
        with op.batch_alter_table("journal_entries") as batch:
            for name, column_type in COLUMNS.items():
                batch.alter_column(name, existing_type=column_type, nullable=False, server_default=defaults[name])

    _create_index_if_missing("ix_journal_entries_entry_day", "journal_entries", ["entry_day"])
    _create_index_if_missing(
        "uq_journal_entries_user_day_live", "journal_entries", ["user_id", "entry_day"], unique=True,
        postgresql_where=sa.text("is_deleted = false"), sqlite_where=sa.text("is_deleted = 0"),
    )
    print(f"[migrations] Entries given a day: {dated}. Merged into another entry of the same day: {merged}.")


def downgrade():
    """Drops every kept earlier version. Merged entries stay soft-deleted, with their text."""
    op.drop_index("uq_journal_entries_user_day_live", table_name="journal_entries")
    op.drop_index("ix_journal_entries_entry_day", table_name="journal_entries")
    op.drop_table("entry_revisions")
    for name in COLUMNS:
        op.drop_column("journal_entries", name)
