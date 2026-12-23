from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def accession_ref():
    return sa.Column("accession", sa.String, sa.ForeignKey("filing.accession", ondelete="CASCADE"), primary_key=True)


def key(name):
    return sa.Column(name, sa.BigInteger, primary_key=True, autoincrement=False)


def column(name, kind, nullable=False):
    return sa.Column(name, kind, nullable=nullable)


def upgrade():
    op.create_table("issuer", key("cik"), column("ticker", sa.String), column("name", sa.String))
    op.create_table("owner", key("cik"), column("name", sa.String))
    op.create_table(
        "filing",
        sa.Column("accession", sa.String, primary_key=True),
        sa.Column("issuer_cik", sa.BigInteger, sa.ForeignKey("issuer.cik"), nullable=False),
        column("form", sa.String),
        column("filed_date", sa.Date),
        column("accepted_at", sa.DateTime(timezone=True)),
        column("precise", sa.Boolean),
        column("orig_filed_date", sa.Date, True),
        column("aff10b5one", sa.Boolean),
    )
    op.create_index("ix_filing_issuer_cik", "filing", ["issuer_cik"])
    op.create_table(
        "filing_owner",
        accession_ref(),
        sa.Column("owner_cik", sa.BigInteger, sa.ForeignKey("owner.cik"), primary_key=True),
        column("officer", sa.Boolean),
        column("director", sa.Boolean),
    )
    op.create_table(
        "transaction",
        accession_ref(),
        key("seq"),
        column("code", sa.String),
        column("date", sa.Date),
        column("shares", sa.Float, True),
        column("price", sa.Float, True),
        column("acquired", sa.String),
        column("direct", sa.Boolean),
        column("derivative", sa.Boolean),
    )
    op.create_table("quarantine", accession_ref(), key("seq"), column("reason", sa.String), column("raw", sa.String))
    op.create_table(
        "price_bar",
        sa.Column("ticker", sa.String, primary_key=True),
        sa.Column("date", sa.Date, primary_key=True),
        column("close", sa.Float),
    )


def downgrade():
    for name in ("price_bar", "quarantine", "transaction", "filing_owner", "filing", "owner", "issuer"):
        op.drop_table(name)
