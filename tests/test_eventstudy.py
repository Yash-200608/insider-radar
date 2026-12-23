from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from radar.cluster import Buy, Cluster, find_clusters
from radar.eventstudy import PricesDisabled, car, run_study, session_index
from radar.parse import EASTERN

DAYS = pd.bdate_range("2022-01-03", periods=600)
EVENT = 400


def at(position, hour=17):
    day = DAYS[position]
    return datetime(day.year, day.month, day.day, hour, tzinfo=EASTERN)


def event(signal, cik=1):
    return Cluster(cik, signal.date(), signal, (1, 2), 1000.0)


def prices(returns):
    return pd.Series(100 * np.cumprod(1 + returns), index=DAYS)


@pytest.fixture
def market_returns():
    return np.random.default_rng(1).normal(0, 0.01, len(DAYS))


def stock_returns(market_returns, drift=0.005, noise=0.0):
    returns = 0.0002 + 1.5 * market_returns + np.random.default_rng(2).normal(0, noise, len(DAYS))
    returns[EVENT + 1:EVENT + 121] += drift
    return returns


def test_known_alpha_recovered(market_returns):
    result = car(event(at(EVENT)), prices(stock_returns(market_returns)), prices(market_returns))
    assert result.status == "ok"
    assert result.day0 == DAYS[EVENT + 1].date()
    for window in (1, 20, 60, 120):
        assert result.car[window] == pytest.approx(0.005 * window)
    assert result.beta == pytest.approx(1.5)


def test_no_future_data_in_estimation(market_returns):
    base = stock_returns(market_returns, noise=0.01)
    changed = base.copy()
    changed[EVENT + 1 - 29:] += 0.05
    first = car(event(at(EVENT)), prices(base), prices(market_returns))
    second = car(event(at(EVENT)), prices(changed), prices(market_returns))
    assert (first.alpha, first.beta) == pytest.approx((second.alpha, second.beta))


def test_after_close_filing_starts_next_session():
    friday = next(i for i in range(10, 20) if DAYS[i].weekday() == 4)
    assert session_index(DAYS, at(friday, 16)) == friday + 1
    assert session_index(DAYS, at(friday, 10)) == friday
    saturday = DAYS[friday] + pd.Timedelta(days=1)
    assert session_index(DAYS, datetime(saturday.year, saturday.month, saturday.day, 10, tzinfo=EASTERN)) == friday + 1


class Fake:
    def __init__(self, series):
        self.series = series

    def daily(self, ticker, start, end):
        return self.series.get(ticker, pd.Series(dtype=float))


def test_missing_prices_reported_not_dropped_silently(market_returns):
    provider = Fake({"AAA": prices(stock_returns(market_returns)), "IWM": prices(market_returns),
                     "NEW": prices(stock_returns(market_returns)).iloc[EVENT - 20:]})
    events = [event(at(EVENT)), event(at(EVENT), 2), event(at(EVENT), 3), event(at(590), 1)]
    study = run_study(events, {1: "AAA", 2: "GONE", 3: "NEW"}, provider, ["IWM"], bootstrap=50, placebo=10)
    result = study["benchmarks"]["IWM"]
    assert study["events"] == 4
    assert {(m["id"].split("-")[0], m["reason"]) for m in result["missing"]} == {
        ("2", "no_prices"), ("3", "insufficient_estimation"), ("1", "incomplete_window")}
    assert result["windows"][1]["market_model"]["n"] == 2
    assert result["windows"][120]["market_model"]["n"] == 1
    assert result["windows"][120]["market_adjusted"]["n"] == 2


def test_summary_has_interval_and_placebo(market_returns):
    provider = Fake({"AAA": prices(stock_returns(market_returns, noise=0.002)), "IWM": prices(market_returns)})
    study = run_study([event(at(EVENT))], {1: "AAA"}, provider, ["IWM"], bootstrap=50, placebo=20)
    summary = study["benchmarks"]["IWM"]["windows"][20]["market_model"]
    assert summary["low"] <= summary["mean"] <= summary["high"]
    assert summary["placebo_p"] < 0.1
    assert abs(summary["placebo_mean"]) < summary["mean"]


def test_radar_runs_with_prices_disabled():
    buys = [Buy(1, i, at(EVENT).date(), at(EVENT), 1.0) for i in (1, 2)]
    events = find_clusters(buys)
    assert len(events) == 1
    with pytest.raises(PricesDisabled):
        run_study(events, {1: "AAA"}, None, ["IWM"])


def test_impossible_price_jump_is_reported_not_averaged(market_returns):
    returns = stock_returns(market_returns)
    returns[EVENT + 30] = 250.0
    result = car(event(at(EVENT)), prices(returns), prices(market_returns))
    assert result.status == "price_break"
    assert result.car[20] == pytest.approx(0.1)
    assert result.car[60] is None and result.adjusted[120] is None
    later = car(event(at(EVENT + 100)), prices(returns), prices(market_returns))
    assert later.beta == pytest.approx(1.5, abs=0.1)
