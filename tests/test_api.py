from dataclasses import replace
from datetime import datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from radar import db
from radar.api import create_app
from radar.config import load_config
from radar.parse import EASTERN, Filing, Owner, Txn
from radar.price import DbPrices, store


def filing(accession, cik, ticker, owner, day):
    when = datetime(2024, day.month, day.day, 17, tzinfo=EASTERN)
    return Filing(accession, "4", cik, f"{ticker} Inc", ticker, when.date(), when, True,
                  owners=[Owner(owner, f"Owner {owner}", True, False)],
                  transactions=[Txn(1, "P", day, 100.0 + owner, 10.0, "A", True, False)])


@pytest.fixture
def data(clean):
    days = [datetime(2024, m, d).date() for m, d in ((3, 4), (3, 6), (6, 3), (6, 5))]
    db.save(clean, [
        filing("a", 1, "AAA", 11, days[0]), filing("b", 1, "AAA", 12, days[1]),
        filing("c", 2, "BBB", 21, days[2]), filing("d", 2, "BBB", 22, days[3]),
    ])
    index = pd.bdate_range("2023-01-02", "2024-12-31")
    for offset, ticker in enumerate(("AAA", "BBB", "IWM", "SPY")):
        store(clean, ticker, pd.Series([100 + i * (1 + offset / 10) + i % 7 for i in range(len(index))], index=index,
                                       dtype=float))
    return clean


def client(engine, prices=True):
    config = load_config()
    config["study"].update(bootstrap=20, placebo=5)
    return TestClient(create_app(engine, DbPrices(engine) if prices else None, config))


def test_filters_and_pagination(data):
    api = client(data)
    page = api.get("/clusters", params={"limit": 1}).json()
    assert page["total"] == 2
    assert [c["ticker"] for c in page["items"]] == ["BBB"]
    assert api.get("/clusters", params={"limit": 1, "offset": 1}).json()["items"][0]["ticker"] == "AAA"
    assert api.get("/clusters", params={"ticker": "aaa"}).json()["total"] == 1
    assert api.get("/clusters", params={"cik": 2}).json()["total"] == 1
    assert api.get("/clusters", params={"since": "2024-05-01"}).json()["total"] == 1
    assert api.get("/clusters", params={"min_insiders": 3}).json()["total"] == 0
    assert api.get("/clusters", params={"limit": 0}).status_code == 422


def test_cluster_and_company_detail(data):
    api = client(data)
    detail = api.get("/clusters/1-20240304").json()
    assert detail["insiders"] == 2
    assert [b["insider_name"] for b in detail["buys"]] == ["Owner 11", "Owner 12"]
    company = api.get("/companies/1").json()
    assert company["ticker"] == "AAA" and len(company["buys"]) == 2 and len(company["clusters"]) == 1
    assert api.get("/companies").json() == [
        {"cik": 1, "ticker": "AAA", "name": "AAA Inc"}, {"cik": 2, "ticker": "BBB", "name": "BBB Inc"}]


def test_unknown_id_404(data):
    api = client(data)
    assert api.get("/clusters/9-20240101").status_code == 404
    assert api.get("/companies/999").status_code == 404


def test_study_503_when_prices_disabled(data):
    api = client(data, prices=False)
    assert api.get("/study").status_code == 503
    assert api.get("/clusters").status_code == 200


def test_study_reports_sample_size_and_refreshes(data):
    api = client(data)
    study = api.get("/study").json()
    assert study["events"] == 2
    assert study["benchmarks"]["IWM"]["windows"]["1"]["market_model"]["n"] == 2
    assert study["notes"]
    day = datetime(2024, 9, 3).date()
    db.save(data, [filing("e", 1, "AAA", 11, day), filing("f", 1, "AAA", 12, day)])
    assert api.get("/study").json()["events"] == 3


def test_large_only_applies_the_minimum_everywhere(data):
    day = datetime(2024, 9, 3).date()
    small = [filing(a, 1, "AAA", o, day) for a, o in (("e", 11), ("f", 12))]
    big = [replace(f, transactions=[replace(f.transactions[0], shares=5000.0)])
           for f in (filing("g", 2, "BBB", 21, day), filing("h", 2, "BBB", 22, day))]
    db.save(data, [*small, *big])
    api = client(data)
    assert api.get("/clusters").json()["total"] == 4
    large = api.get("/clusters", params={"large_only": True}).json()
    assert [c["id"] for c in large["items"]] == ["2-20240903"]
    assert len(api.get("/clusters/2-20240903", params={"large_only": True}).json()["buys"]) == 2
    assert api.get("/companies/1", params={"large_only": True}).json()["buys"] == []
    every = api.get("/study").json()
    filtered = api.get("/study", params={"large_only": True}).json()
    assert (every["events"], every["min_buy_value"]) == (4, 0)
    assert (filtered["events"], filtered["min_buy_value"]) == (1, 10000)
