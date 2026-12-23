from pathlib import Path

import httpx
import pytest
import streamlit
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).parents[1] / "dashboard" / "app.py")

CLUSTER = {"id": "1-20240304", "cik": 1, "ticker": "AAA", "name": "AAA Inc", "first_trade": "2024-03-04",
           "signal_date": "2024-03-06T17:00:00-05:00", "insiders": 2, "value": 2230.0, "unpriced_buys": 0}
SUMMARY = {"n": 7, "mean": 0.02, "median": 0.01, "low": -0.01, "high": 0.05, "placebo_mean": 0.0, "placebo_p": 0.2}
FULL = {
    "/clusters": {"total": 1, "items": [CLUSTER]},
    "/companies": [{"cik": 1, "ticker": "AAA", "name": "AAA Inc"}],
    "/companies/1": {"cik": 1, "ticker": "AAA", "name": "AAA Inc", "clusters": [CLUSTER],
                     "buys": [{"insider": 11, "insider_name": "Owner 11", "trade_date": "2024-03-04",
                               "public_at": "2024-03-04T17:00:00-05:00", "value": 1110.0}]},
    "/study": {"events": 8, "notes": ["Survivorship bias applies."], "benchmarks": {"IWM": {
        "windows": {"20": {"market_model": SUMMARY, "market_adjusted": SUMMARY}},
        "missing": [{"id": "x", "ticker": "GONE", "reason": "no_prices"}]}}},
}
EMPTY = {"/clusters": {"total": 0, "items": []}, "/companies": []}


def fake(routes):
    def get(url, params=None, timeout=None):
        path = url.removeprefix("http://127.0.0.1:8000")
        request = httpx.Request("GET", url)
        if path in routes:
            return httpx.Response(200, json=routes[path], request=request)
        return httpx.Response(503, json={"detail": "prices are disabled"}, request=request)

    return get


@pytest.fixture
def run(monkeypatch):
    def start(get):
        monkeypatch.delenv("RADAR_API", raising=False)
        monkeypatch.setattr(httpx, "get", get)
        streamlit.cache_data.clear()
        app = AppTest.from_file(APP, default_timeout=30).run()
        assert not app.exception
        return app

    return start


def test_dashboard_smoke(run):
    app = run(fake(FULL))
    assert app.dataframe[0].value["ticker"].tolist() == ["AAA"]
    study = app.dataframe[-1].value
    assert study["n"].tolist() == [7, 7]
    assert any("GONE" in str(table.value.values) for table in app.dataframe)


def test_empty_state_renders(run):
    app = run(fake(EMPTY))
    assert any("No clusters" in box.value for box in app.info)
    assert any("prices are disabled" in box.value for box in app.info)


def test_api_down_is_reported(run):
    def refused(url, params=None, timeout=None):
        raise httpx.ConnectError("refused")

    app = run(refused)
    assert "Cannot reach the API" in app.error[0].value


def test_study_shows_both_and_checkbox_filters(run):
    calls = []
    answer = fake(FULL)

    def get(url, params=None, timeout=None):
        calls.append((url.removeprefix("http://127.0.0.1:8000"), dict(params or {})))
        return answer(url, params, timeout)

    app = run(get)
    assert {p["large_only"] for path, p in calls if path == "/study"} == {False, True}
    assert [h.value for h in app.header] == ["All buys", "Small buys ignored"]
    calls.clear()
    app.checkbox[0].check().run()
    assert all(p["large_only"] for path, p in calls if path in ("/clusters", "/companies/1"))


def test_rerun_does_not_call_the_api_again(run):
    calls = []
    answer = fake(FULL)

    def get(url, params=None, timeout=None):
        calls.append(url)
        return answer(url, params, timeout)

    app = run(get)
    assert calls
    calls.clear()
    app.run()
    assert not app.exception and calls == []
