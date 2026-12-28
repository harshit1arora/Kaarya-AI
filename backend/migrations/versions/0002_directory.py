"""Keep enrollment metadata separate from verified identity."""
from alembic import op
import sqlalchemy as sa

revision = "0002_directory"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    # 0001 creates the current ORM schema on fresh installations.
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("profiles")}
    for name, kind in (("profession", sa.String(100)), ("contact_email", sa.String(254)),
                       ("provider", sa.String(32)), ("enrolled_at", sa.DateTime(timezone=True))):
        if name not in existing:
            op.add_column("profiles", sa.Column(name, kind, nullable=True))


def downgrade():
    for name in ("profession", "contact_email", "provider", "enrolled_at"):
        op.drop_column("profiles", name)
