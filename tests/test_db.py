from dataclasses import replace
from datetime import date, datetime

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import event, func, select

from radar import db
from radar.bulk import read_quarter
from radar.parse import EASTERN, Filing, Owner, Txn, parse_form4

from conftest import FIXTURES

DAY6 = datetime(2024, 3, 6, 17, 0, tzinfo=EASTERN)
DAY20 = datetime(2024, 3, 20, 17, 0, tzinfo=EASTERN)


def buy_filing(fixture_bytes, accession="x-1"):
    return parse_form4(fixture_bytes("form4_buy.xml"), accession, DAY6)


def count(engine, table):
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(table)).scalar_one()


def test_migration_matches_models(engine):
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), db.metadata) == []


def test_only_code_P_non_derivative_marked_buy(clean, fixture_bytes):
    db.save(clean, [buy_filing(fixture_bytes)])
    buys = db.load_buys(clean)
    assert [(b.cik, b.value) for b in buys] == [(100, 12500.0)]
    assert count(clean, db.transaction) == 3


def test_non_officer_non_director_excluded(clean, fixture_bytes):
    filing = buy_filing(fixture_bytes)
    db.save(clean, [replace(filing, owners=[Owner(201, "Fund", False, False)])])
    assert db.load_buys(clean) == []


def test_amendment_supersedes_original(clean, fixture_bytes):
    amendment = parse_form4(fixture_bytes("form4_amendment.xml"), "x-2", DAY20)
    db.save(clean, [amendment])
    db.save(clean, [buy_filing(fixture_bytes)])
    buys = db.load_buys(clean)
    assert [b.value for b in buys] == [13750.0]
    assert buys[0].public_at == DAY6


def test_partial_amendment_keeps_other_lines(clean, fixture_bytes):
    original = buy_filing(fixture_bytes)
    second = replace(original.transactions[0], seq=7, date=original.transactions[0].date.replace(day=4), shares=1)
    db.save(clean, [replace(original, transactions=[*original.transactions, second])])
    db.save(clean, [parse_form4(fixture_bytes("form4_amendment.xml"), "x-2", DAY20)])
    assert sorted(b.value for b in db.load_buys(clean)) == [12.5, 13750.0]


def test_joint_filers_count_once(clean, fixture_bytes):
    filing = buy_filing(fixture_bytes)
    joint = replace(filing, owners=[*filing.owners, Owner(300, "Doe Family LP", False, False)])
    db.save(clean, [joint])
    buys = db.load_buys(clean)
    assert len(buys) == 1
    assert buys[0].insider == 201


def test_same_indirect_trade_in_two_filings_counts_once(clean, fixture_bytes):
    filing = buy_filing(fixture_bytes)
    indirect = [replace(filing.transactions[0], direct=False)]
    db.save(clean, [
        replace(filing, transactions=indirect),
        replace(filing, accession="x-9", owners=[Owner(400, "Trustee", False, True)], transactions=indirect),
    ])
    buys = db.load_buys(clean)
    assert len(buys) == 1 and buys[0].insider == 201


def test_reingest_is_idempotent(clean):
    filings = list(read_quarter(FIXTURES / "bulk_min"))
    db.save(clean, filings)
    first = [count(clean, t) for t in db.metadata.sorted_tables], db.load_buys(clean)
    db.save(clean, filings)
    assert ([count(clean, t) for t in db.metadata.sorted_tables], db.load_buys(clean)) == first
    assert count(clean, db.quarantine) == 1


def test_bulk_does_not_downgrade_precise_acceptance_time(clean, fixture_bytes):
    db.save(clean, [buy_filing(fixture_bytes, "a-1")])
    db.save(clean, read_quarter(FIXTURES / "bulk_min", ciks={100}))
    assert db.load_buys(clean)[0].public_at == DAY6


def priced(fixture_bytes, price, extra=6):
    filing = buy_filing(fixture_bytes)
    line = filing.transactions[0]
    others = [replace(line, seq=10 + i, code="S", acquired="D", price=12.0) for i in range(extra)]
    return replace(filing, transactions=[replace(line, price=price), *others])


def test_implausible_or_empty_price_leaves_value_unknown(clean, fixture_bytes):
    for price in (257900.0, 0.0, None):
        db.save(clean, [priced(fixture_bytes, price)])
        assert [b.value for b in db.load_buys(clean)] == [None]


def test_large_price_backed_by_market_is_kept(clean, fixture_bytes):
    db.save(clean, [priced(fixture_bytes, 500.0)])
    assert db.load_buys(clean)[0].value is None
    with clean.begin() as conn:
        conn.execute(db.price_bar.insert(), [{"ticker": "ACME", "date": date(2024, 3, 5), "close": 450.0}])
    assert db.load_buys(clean)[0].value == 500_000.0


def test_price_is_trusted_without_enough_filings_to_compare(clean, fixture_bytes):
    db.save(clean, [priced(fixture_bytes, 500.0, extra=1)])
    assert db.load_buys(clean)[0].value == 500_000.0


def test_save_statement_count_does_not_grow_with_the_batch(clean):
    day = datetime(2024, 3, 4, 17, tzinfo=EASTERN)
    batch = [Filing(f"n{i}", "4", 1, "AAA Inc", "AAA", day.date(), day, True,
                    owners=[Owner(10 + i % 3, "x", True, False)],
                    transactions=[Txn(1, "P", day.date(), 10.0, 5.0, "A", True, False)]) for i in range(200)]
    count = []
    listen = lambda *args: count.append(1)
    event.listen(clean, "before_cursor_execute", listen)
    try:
        assert db.save(clean, batch) == 200
        assert len(count) <= 12
        count.clear()
        assert db.save(clean, batch) == 200
        assert len(count) <= 12
    finally:
        event.remove(clean, "before_cursor_execute", listen)
