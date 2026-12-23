from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from lxml import etree

EASTERN = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Owner:
    cik: int
    name: str
    officer: bool
    director: bool


@dataclass(frozen=True)
class Txn:
    seq: int
    code: str
    date: date
    shares: float | None
    price: float | None
    acquired: str
    direct: bool
    derivative: bool


@dataclass(frozen=True)
class Quarantined:
    seq: int
    reason: str
    raw: str


@dataclass(frozen=True)
class Filing:
    accession: str
    form: str
    issuer_cik: int
    issuer_name: str
    ticker: str
    filed_date: date
    accepted_at: datetime
    precise: bool
    orig_filed_date: date | None = None
    aff10b5one: bool = False
    owners: list[Owner] = field(default_factory=list)
    transactions: list[Txn] = field(default_factory=list)
    quarantined: list[Quarantined] = field(default_factory=list)


def flag(value):
    return (value or "").strip().lower() in ("1", "true")


def number(value):
    value = (value or "").strip()
    return float(value) if value else None


def build_txn(seq, raw_date, parse_date, code, shares, price, acquired, ownership, derivative):
    try:
        when = parse_date(raw_date.strip())
    except ValueError:
        return Quarantined(seq, "bad date", raw_date)
    if not 1990 <= when.year <= 2100:
        return Quarantined(seq, "bad date", raw_date)
    try:
        shares, price = number(shares), number(price)
    except ValueError:
        return Quarantined(seq, "bad number", f"{shares}|{price}")
    return Txn(seq, (code or "").strip().upper(), when, shares, price,
               (acquired or "").strip().upper(), (ownership or "").strip().upper() != "I", derivative)


def parse_form4(content, accession, accepted_at, filed_date=None):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(content, parser)
    text = lambda node, path: (node.findtext(path) or "").strip()
    owners = [
        Owner(
            int(text(node, "reportingOwnerId/rptOwnerCik")),
            text(node, "reportingOwnerId/rptOwnerName"),
            flag(text(node, "reportingOwnerRelationship/isOfficer")),
            flag(text(node, "reportingOwnerRelationship/isDirector")),
        )
        for node in root.findall("reportingOwner")
    ]
    nodes = [(n, False) for n in root.findall("nonDerivativeTable/nonDerivativeTransaction")]
    nodes += [(n, True) for n in root.findall("derivativeTable/derivativeTransaction")]
    transactions, quarantined = [], []
    for seq, (node, derivative) in enumerate(nodes, 1):
        row = build_txn(
            seq,
            text(node, "transactionDate/value"),
            lambda s: date.fromisoformat(s[:10]),
            text(node, "transactionCoding/transactionCode"),
            text(node, "transactionAmounts/transactionShares/value"),
            text(node, "transactionAmounts/transactionPricePerShare/value"),
            text(node, "transactionAmounts/transactionAcquiredDisposedCode/value"),
            text(node, "ownershipNature/directOrIndirectOwnership/value"),
            derivative,
        )
        (quarantined if isinstance(row, Quarantined) else transactions).append(row)
    original = text(root, "dateOfOriginalSubmission")
    return Filing(
        accession=accession,
        form=text(root, "documentType"),
        issuer_cik=int(text(root, "issuer/issuerCik")),
        issuer_name=text(root, "issuer/issuerName"),
        ticker=text(root, "issuer/issuerTradingSymbol").upper(),
        filed_date=filed_date or accepted_at.astimezone(EASTERN).date(),
        accepted_at=accepted_at,
        precise=True,
        orig_filed_date=date.fromisoformat(original[:10]) if original else None,
        aff10b5one=flag(text(root, "aff10b5One")),
        owners=owners,
        transactions=transactions,
        quarantined=quarantined,
    )
