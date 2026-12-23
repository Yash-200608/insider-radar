import os
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from statistics import median

from alembic import command
from alembic.config import Config
from sqlalchemy import (BigInteger, Boolean, Column, Date, DateTime, Float, ForeignKey, Integer, MetaData, String,
                        Table, create_engine, delete, func, select)
from sqlalchemy.dialects.postgresql import insert

from radar.cluster import Buy
from radar.parse import EASTERN

ROOT = Path(__file__).resolve().parents[2]
PRICE_MULTIPLE = 10
MARKET_MULTIPLE = 5
MIN_REFERENCES = 5
metadata = MetaData()


def accession_ref():
    return Column("accession", String, ForeignKey("filing.accession", ondelete="CASCADE"), primary_key=True)


issuer = Table("issuer", metadata,
               Column("cik", BigInteger, primary_key=True, autoincrement=False),
               Column("ticker", String, nullable=False),
               Column("name", String, nullable=False))
owner = Table("owner", metadata,
              Column("cik", BigInteger, primary_key=True, autoincrement=False),
              Column("name", String, nullable=False))
filing = Table("filing", metadata,
               Column("accession", String, primary_key=True),
               Column("issuer_cik", BigInteger, ForeignKey("issuer.cik"), nullable=False, index=True),
               Column("form", String, nullable=False),
               Column("filed_date", Date, nullable=False),
               Column("accepted_at", DateTime(timezone=True), nullable=False),
               Column("precise", Boolean, nullable=False),
               Column("orig_filed_date", Date),
               Column("aff10b5one", Boolean, nullable=False))
filing_owner = Table("filing_owner", metadata,
                     accession_ref(),
                     Column("owner_cik", BigInteger, ForeignKey("owner.cik"), primary_key=True),
                     Column("officer", Boolean, nullable=False),
                     Column("director", Boolean, nullable=False))
transaction = Table("transaction", metadata,
                    accession_ref(),
                    Column("seq", BigInteger, primary_key=True, autoincrement=False),
                    Column("code", String, nullable=False),
                    Column("date", Date, nullable=False),
                    Column("shares", Float),
                    Column("price", Float),
                    Column("acquired", String, nullable=False),
                    Column("direct", Boolean, nullable=False),
                    Column("derivative", Boolean, nullable=False))
quarantine = Table("quarantine", metadata,
                   accession_ref(),
                   Column("seq", BigInteger, primary_key=True, autoincrement=False),
                   Column("reason", String, nullable=False),
                   Column("raw", String, nullable=False))
price_bar = Table("price_bar", metadata,
                  Column("ticker", String, primary_key=True),
                  Column("date", Date, primary_key=True),
                  Column("close", Float, nullable=False))


def database_url(name="RADAR_DATABASE_URL"):
    if os.environ.get(name):
        return os.environ[name]
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name:
                return value.strip()
    raise RuntimeError(f"{name} is not set; run: python scripts/db.py start")


def make_engine(url=None):
    return create_engine(url or database_url())


def migrate(url):
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(config, "head")


def chunked(values, size=10000):
    values = list(values)
    return [values[i:i + size] for i in range(0, len(values), size)]


def insert_all(conn, statement, rows):
    if rows:
        conn.execute(statement, rows)


def save(engine, filings):
    filings = list(filings)
    if not filings:
        return 0
    ciks = {item.issuer_cik for item in filings}
    with engine.begin() as conn:
        stored = {}
        for part in chunked({item.accession for item in filings}):
            stored.update(conn.execute(
                select(filing.c.accession, filing.c.precise).where(filing.c.accession.in_(part))).all())
        latest = dict(conn.execute(select(filing.c.issuer_cik, func.max(filing.c.filed_date))
                                   .where(filing.c.issuer_cik.in_(ciks)).group_by(filing.c.issuer_cik)).all())
        before = {row.cik: (row.ticker, row.name)
                  for row in conn.execute(select(issuer).where(issuer.c.cik.in_(ciks)))}
        issuers, kept, names, saved = dict(before), {}, {}, 0
        for item in filings:
            known = kept[item.accession].precise if item.accession in kept else stored.get(item.accession)
            if known and not item.precise:
                continue
            newest = latest.get(item.issuer_cik)
            if item.issuer_cik not in issuers or (item.ticker and (newest is None or item.filed_date >= newest)):
                issuers[item.issuer_cik] = item.ticker, item.issuer_name
            latest[item.issuer_cik] = max(newest or item.filed_date, item.filed_date)
            kept[item.accession] = item
            for person in {o.cik: o for o in item.owners}.values():
                names.setdefault(person.cik, person.name)
            saved += 1
        upsert = insert(issuer)
        insert_all(conn, upsert.on_conflict_do_update(
            index_elements=["cik"], set_={"ticker": upsert.excluded.ticker, "name": upsert.excluded.name}),
            [{"cik": cik, "ticker": ticker, "name": name}
             for cik, (ticker, name) in issuers.items() if before.get(cik) != (ticker, name)])
        for part in chunked(accession for accession in kept if accession in stored):
            conn.execute(delete(filing).where(filing.c.accession.in_(part)))
        insert_all(conn, filing.insert(), [
            {"accession": item.accession, "issuer_cik": item.issuer_cik, "form": item.form,
             "filed_date": item.filed_date, "accepted_at": item.accepted_at, "precise": item.precise,
             "orig_filed_date": item.orig_filed_date, "aff10b5one": item.aff10b5one} for item in kept.values()])
        holders = {(item.accession, person.cik): person for item in kept.values() for person in item.owners}
        insert_all(conn, insert(owner).on_conflict_do_nothing(),
                   [{"cik": cik, "name": name} for cik, name in names.items()])
        insert_all(conn, filing_owner.insert(), [
            {"accession": accession, "owner_cik": cik, "officer": person.officer, "director": person.director}
            for (accession, cik), person in holders.items()])
        for table, attribute in ((transaction, "transactions"), (quarantine, "quarantined")):
            insert_all(conn, table.insert(), [{"accession": item.accession, **vars(line)}
                                              for item in kept.values() for line in getattr(item, attribute)])
    return saved


def load_filings(conn, cik=None):
    query = select(filing).order_by(filing.c.accepted_at, filing.c.accession)
    if cik is not None:
        query = query.where(filing.c.issuer_cik == cik)
    filings = {row.accession: {**row._mapping, "owners": {}, "lines": []} for row in conn.execute(query)}
    owner_query = select(filing_owner)
    line_query = select(transaction).order_by(transaction.c.accession, transaction.c.seq)
    if cik is not None:
        owner_query = owner_query.join(filing).where(filing.c.issuer_cik == cik)
        line_query = line_query.join(filing).where(filing.c.issuer_cik == cik)
    for row in conn.execute(owner_query):
        filings[row.accession]["owners"][row.owner_cik] = row.officer or row.director
    for row in conn.execute(line_query):
        item = filings[row.accession]
        item["lines"].append({**row._mapping, "public_at": item["accepted_at"]})
    return list(filings.values())


def line_key(line):
    return line["code"], line["date"], line["derivative"]


def apply_amendments(filings):
    by_issuer = defaultdict(list)
    for item in filings:
        by_issuer[item["issuer_cik"]].append(item)
    for items in by_issuer.values():
        for amendment in items:
            if amendment["form"] != "4/A" or not amendment["orig_filed_date"] or not amendment["lines"]:
                continue
            day = amendment["orig_filed_date"]
            targets = [
                other for other in items
                if other is not amendment
                and other["owners"].keys() & amendment["owners"].keys()
                and ((other["form"] == "4" and other["filed_date"] == day)
                     or (other["form"] == "4/A" and other["orig_filed_date"] == day
                         and other["accepted_at"] < amendment["accepted_at"]))
            ]
            keys = {line_key(line) for line in amendment["lines"]}
            matched = any(line_key(line) in keys for other in targets for line in other["lines"])
            public = {}
            for other in targets:
                kept = []
                for line in other["lines"]:
                    if line_key(line) in keys:
                        key = line_key(line)
                        public[key] = min(public.get(key, line["public_at"]), line["public_at"])
                    elif matched or len(targets) > 1:
                        kept.append(line)
                other["lines"] = kept
            for line in amendment["lines"]:
                line["public_at"] = public.get(line_key(line), line["public_at"])


class Groups:
    def __init__(self):
        self.parent = {}

    def find(self, item):
        self.parent.setdefault(item, item)
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def join(self, first, second):
        self.parent[self.find(first)] = self.find(second)


def filed_prices(filings):
    found = defaultdict(list)
    for item in filings:
        found[item["issuer_cik"]] += [(line["date"], line["price"]) for line in item["lines"]
                                      if not line["derivative"] and line["price"]]
    for prices in found.values():
        prices.sort()
    return found


def line_value(line, cik, prices, market_close):
    price = line["price"]
    if not price or line["shares"] is None:
        return None
    dated = prices[cik]
    first = bisect_left(dated, (line["date"] - timedelta(days=365),))
    last = bisect_right(dated, (line["date"] + timedelta(days=365), float("inf")))
    near = [p for _, p in dated[first:last]]
    if len(near) >= MIN_REFERENCES and price > PRICE_MULTIPLE * median(near):
        close = market_close(cik, line["date"]) if market_close else None
        if close is None or price > MARKET_MULTIPLE * close:
            return None
    return line["shares"] * price


def effective_buys(filings, market_close=None):
    apply_amendments(filings)
    prices = filed_prices(filings)
    groups, trades, purchases = defaultdict(Groups), {}, []
    for item in filings:
        lines = [line for line in item["lines"]
                 if line["code"] == "P" and not line["derivative"] and line["acquired"] == "A"]
        if not lines or not any(item["owners"].values()):
            continue
        cik = item["issuer_cik"]
        first, *others = sorted(item["owners"])
        groups[cik].find(first)
        for other in others:
            groups[cik].join(first, other)
        for line in lines:
            key = cik, line["date"], line["shares"], line["price"]
            if key in trades:
                other_owner, other_direct = trades[key]
                if not (line["direct"] and other_direct):
                    groups[cik].join(first, other_owner)
            else:
                trades[key] = first, line["direct"]
        purchases.append((item, first, lines))
    eligible = defaultdict(set)
    for item, first, _ in purchases:
        root = item["issuer_cik"], groups[item["issuer_cik"]].find(first)
        eligible[root] |= {cik for cik, inside in item["owners"].items() if inside}
    seen, buys = Counter(), []
    for item, first, lines in sorted(purchases, key=lambda p: min(line["public_at"] for line in p[2])):
        cik = item["issuer_cik"]
        insider = min(eligible[cik, groups[cik].find(first)])
        here = Counter()
        for line in lines:
            key = cik, insider, line["date"], line["shares"], line["price"]
            here[key] += 1
            if here[key] <= seen[key]:
                continue
            value = line_value(line, cik, prices, market_close)
            buys.append(Buy(cik, insider, line["date"], line["public_at"].astimezone(EASTERN), value))
        seen |= here
    return buys


def load_buys(engine, cik=None):
    with engine.connect() as conn:
        def market_close(issuer_cik, day):
            query = (select(price_bar.c.close).join(issuer, issuer.c.ticker == price_bar.c.ticker)
                     .where(issuer.c.cik == issuer_cik, price_bar.c.date.between(day, day + timedelta(days=7)))
                     .order_by(price_bar.c.date).limit(1))
            return conn.execute(query).scalar_one_or_none()

        return effective_buys(load_filings(conn, cik), market_close)
