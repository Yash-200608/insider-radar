from datetime import date, datetime

import httpx
import pytest

from radar.edgar import Edgar
from radar.parse import EASTERN

from conftest import FIXTURES


def block(accessions, forms, times, docs):
    return {"filingDate": [t[:10] for t in times[:-1]] + ["2024-03-07"], "accessionNumber": accessions, "form": forms, "acceptanceDateTime": times, "primaryDocument": docs}


def handler(request):
    url = str(request.url)
    assert request.headers["user-agent"] == "test agent"
    if url.endswith("CIK0000000100.json"):
        recent = block(["0000000001-24-000001", "0000000001-24-000002"], ["4", "10-K"],
                       ["2024-03-06T17:00:00.000Z", "2024-03-06T17:00:00.000Z"], ["xslF345X05/doc.xml", "k.htm"])
        return httpx.Response(200, json={"sic": "3571", "filings": {"recent": recent, "files": [{"name": "old.json"}]}})
    if url.endswith("old.json"):
        return httpx.Response(200, json=block(["0000000001-04-000001"], ["4/A"], ["2004-03-06T09:00:00.000Z"], ["a.xml"]))
    return httpx.Response(200, content=b"<x/>")


def test_list_form4_filings_includes_older_pages():
    edgar = Edgar("test agent", transport=httpx.MockTransport(handler))
    refs = edgar.form4_refs(100)
    assert [r.form for r in refs] == ["4", "4/A"]
    assert refs[0].url == "https://www.sec.gov/Archives/edgar/data/100/000000000124000001/doc.xml"
    assert refs[0].accepted_at == datetime(2024, 3, 6, 17, 0, tzinfo=EASTERN)


def test_requests_are_spaced():
    slept = []
    edgar = Edgar("test agent", transport=httpx.MockTransport(handler), clock=lambda: 0.0, sleep=slept.append)
    edgar.get("https://www.sec.gov/a")
    edgar.get("https://www.sec.gov/b")
    assert slept and slept[-1] >= 0.1


def test_user_agent_required(monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(RuntimeError, match="SEC_USER_AGENT"):
        Edgar()


def test_official_filing_date_is_kept():
    def route(request):
        if str(request.url).endswith(".json"):
            data = block(["a"], ["4"], ["2024-03-06T22:30:00.000Z"], ["doc.xml"])
            return httpx.Response(200, json={"filings": {"recent": data, "files": []}})
        return httpx.Response(200, content=(FIXTURES / "form4_buy.xml").read_bytes())

    edgar = Edgar("test agent", transport=httpx.MockTransport(route), sleep=lambda s: None)
    ref, = edgar.form4_refs(100)
    assert edgar.filing(ref).filed_date == date(2024, 3, 7)


def test_older_pages_that_end_before_the_start_date_are_not_requested():
    asked = []

    def route(request):
        url = str(request.url)
        asked.append(url.rsplit("/", 1)[1])
        if url.endswith("CIK0000000100.json"):
            recent = block(["a"], ["4"], ["2024-03-06T17:00:00.000Z"], ["doc.xml"])
            files = [{"name": "old.json", "filingTo": "2004-12-31"}, {"name": "mid.json", "filingTo": "2024-01-31"}]
            return httpx.Response(200, json={"filings": {"recent": recent, "files": files}})
        return httpx.Response(200, json=block([], [], [], []) | {"filingDate": []})

    edgar = Edgar("test agent", transport=httpx.MockTransport(route), sleep=lambda s: None)
    edgar.form4_refs(100, since=date(2024, 1, 1))
    assert asked == ["CIK0000000100.json", "mid.json"]
