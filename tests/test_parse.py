from datetime import date, datetime

from radar.bulk import read_quarter
from radar.parse import EASTERN, parse_form4

from conftest import FIXTURES

ACCEPTED = datetime(2024, 3, 6, 17, 0, tzinfo=EASTERN)


def test_xml_fields_parsed(fixture_bytes):
    filing = parse_form4(fixture_bytes("form4_buy.xml"), "x-1", ACCEPTED)
    assert (filing.issuer_cik, filing.ticker, filing.form) == (100, "ACME", "4")
    assert filing.owners[0].director and not filing.owners[0].officer
    first = filing.transactions[0]
    assert (first.code, first.date, first.shares, first.price, first.direct) == ("P", date(2024, 3, 5), 1000, 12.5, True)
    assert [t.derivative for t in filing.transactions] == [False, False, True]


def test_malformed_date_quarantined(fixture_bytes):
    raw = fixture_bytes("form4_buy.xml").replace(b"<value>2024-03-05</value>", b"<value>2024-13-45</value>", 1)
    filing = parse_form4(raw, "x-1", ACCEPTED)
    assert len(filing.transactions) == 2
    assert filing.quarantined[0].reason == "bad date"


def test_bulk_reads_only_form_4_and_requested_issuers():
    filings = list(read_quarter(FIXTURES / "bulk_min", ciks={100}))
    assert [f.accession for f in filings] == ["a-1", "a-2"]
    assert filings[1].owners[0].officer
    assert len(filings[1].transactions) == 1
    assert filings[1].quarantined[0].reason == "bad date"
    assert filings[0].accepted_at == datetime(2024, 3, 6, 23, 59, tzinfo=EASTERN)
    assert not filings[0].precise
