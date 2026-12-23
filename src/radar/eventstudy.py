from dataclasses import dataclass
from datetime import date, time

import numpy as np
import pandas as pd

from radar.parse import EASTERN

WINDOWS = (1, 20, 60, 120)
ESTIMATION = (-250, -30)
MIN_ESTIMATION = 100
CLOSE = time(16, 0)
PRICE_BREAK = 4.0
HISTORY_START = date(2002, 1, 1)


class PricesDisabled(Exception):
    pass


@dataclass(frozen=True)
class CarResult:
    status: str
    day0: date | None
    alpha: float | None
    beta: float | None
    car: dict
    adjusted: dict


def session_index(days, moment):
    local = moment.astimezone(EASTERN)
    day = pd.Timestamp(local.date())
    return int(days.searchsorted(day, side="left" if local.time() < CLOSE else "right"))


def aligned_returns(stock, market):
    days = market.index
    stock = stock.reindex(days)
    returns = stock.pct_change(fill_method=None)
    returns = returns.mask(returns > PRICE_BREAK, np.inf)
    return days, returns.to_numpy(), market.pct_change(fill_method=None).to_numpy()


def abnormal(stock, market, day0, windows, estimation):
    low, high = day0 + estimation[0], day0 + estimation[1]
    alpha = beta = None
    if high >= 0:
        y, x = stock[max(low, 0):high + 1], market[max(low, 0):high + 1]
        usable = np.isfinite(y) & np.isfinite(x)
        if usable.sum() >= MIN_ESTIMATION:
            y, x = y[usable], x[usable]
            spread = x - x.mean()
            beta = float(spread @ (y - y.mean()) / (spread @ spread))
            alpha = float(y.mean() - beta * x.mean())
    model, adjusted = {}, {}
    for window in windows:
        y, x = stock[day0:day0 + window], market[day0:day0 + window]
        complete = len(y) == window and np.isfinite(y).all() and np.isfinite(x).all()
        adjusted[window] = float((y - x).sum()) if complete else None
        model[window] = float((y - alpha - beta * x).sum()) if complete and beta is not None else None
    return alpha, beta, model, adjusted


def empty_result(status, windows):
    nothing = dict.fromkeys(windows)
    return CarResult(status, None, None, None, nothing, dict(nothing))


def result_at(days, stock, market, day0, windows, estimation):
    alpha, beta, model, adjusted = abnormal(stock, market, day0, windows, estimation)
    if np.isinf(stock[day0:day0 + max(windows)]).any():
        status = "price_break"
    elif beta is None:
        status = "insufficient_estimation"
    elif any(value is None for value in model.values()):
        status = "incomplete_window"
    else:
        status = "ok"
    return CarResult(status, days[day0].date(), alpha, beta, model, adjusted)


def car(event, stock, market, windows=WINDOWS, estimation=ESTIMATION):
    if stock.empty or market.empty:
        return empty_result("no_prices", windows)
    days, stock, market = aligned_returns(stock, market)
    day0 = session_index(days, event.signal_date)
    if day0 >= len(days) or event.signal_date.date() < days[0].date():
        return empty_result("outside_price_history", windows)
    return result_at(days, stock, market, day0, windows, estimation)


def bootstrap_interval(values, months, draws, rng):
    groups = [np.array([v for v, m in zip(values, months) if m == month]) for month in sorted(set(months))]
    means = []
    for _ in range(draws):
        picked = rng.integers(0, len(groups), len(groups))
        means.append(np.concatenate([groups[i] for i in picked]).mean())
    low, high = np.percentile(means, [2.5, 97.5])
    return float(low), float(high)


def summarise(pairs, draws, rng):
    if not pairs:
        return {"n": 0, "mean": None, "median": None, "low": None, "high": None}
    values = [value for value, _ in pairs]
    low, high = bootstrap_interval(values, [month for _, month in pairs], draws, rng)
    mean = float(np.mean(values))
    return {"n": len(values), "mean": mean, "median": float(np.median(values)),
            "low": min(low, mean), "high": max(high, mean)}


def placebo_days(stock, event_days, windows, estimation):
    usable = np.flatnonzero(np.isfinite(stock))
    if len(usable) == 0:
        return usable
    reach = max(windows)
    days = np.arange(usable[0] - estimation[0], usable[-1] - reach + 2)
    for day0 in event_days:
        days = days[np.abs(days - day0) >= reach]
    return days


def placebo_means(aligned, events_at, windows, estimation, draws, rng):
    candidates = {
        ticker: placebo_days(aligned[ticker][1], [d for t, d in events_at if t == ticker], windows, estimation)
        for ticker, _ in events_at
    }
    samples = {(kind, w): [] for kind in ("market_model", "market_adjusted") for w in windows}
    for _ in range(draws):
        totals = {key: [] for key in samples}
        for ticker, _ in events_at:
            _, stock, market = aligned[ticker]
            if len(candidates[ticker]) == 0:
                continue
            day0 = int(rng.choice(candidates[ticker]))
            _, _, model, adjusted = abnormal(stock, market, day0, windows, estimation)
            for window in windows:
                for kind, values in (("market_model", model), ("market_adjusted", adjusted)):
                    if values[window] is not None:
                        totals[kind, window].append(values[window])
        for key, values in totals.items():
            if values:
                samples[key].append(np.mean(values))
    return samples


def run_study(events, tickers, provider, benchmarks, windows=WINDOWS, estimation=ESTIMATION,
              bootstrap=2000, placebo=200, seed=0, today=None):
    if provider is None:
        raise PricesDisabled
    today = today or date(2100, 1, 1)
    cache = {}

    def daily(ticker):
        if ticker not in cache:
            cache[ticker] = provider.daily(ticker, HISTORY_START, today)
        return cache[ticker]

    study = {"events": len(events), "benchmarks": {}}
    for benchmark in benchmarks:
        rng = np.random.default_rng(seed)
        market = daily(benchmark)
        results, missing, aligned = [], [], {}
        for event in events:
            ticker = tickers.get(event.cik) or ""
            stock = daily(ticker)
            result = car(event, stock, market, windows, estimation)
            if result.status != "ok":
                missing.append({"id": event.id, "ticker": ticker, "reason": result.status})
            results.append((event, ticker, result))
            if result.day0 is not None:
                aligned[ticker] = aligned_returns(stock, market)
        events_at = [(t, int(aligned[t][0].searchsorted(pd.Timestamp(r.day0))))
                     for _, t, r in results if r.day0 is not None]
        placebos = placebo_means(aligned, events_at, windows, estimation, placebo, rng)
        table = {}
        for window in windows:
            table[window] = {}
            for kind, attribute in (("market_model", "car"), ("market_adjusted", "adjusted")):
                pairs = [(getattr(r, attribute)[window], f"{e.signal_date:%Y-%m}")
                         for e, _, r in results if getattr(r, attribute)[window] is not None]
                summary = summarise(pairs, bootstrap, rng)
                sample = np.array(placebos[kind, window])
                if summary["n"] and len(sample):
                    summary["placebo_mean"] = float(sample.mean())
                    summary["placebo_p"] = float(
                        (1 + (np.abs(sample - sample.mean()) >= abs(summary["mean"] - sample.mean())).sum())
                        / (1 + len(sample)))
                else:
                    summary["placebo_mean"] = summary["placebo_p"] = None
                table[window][kind] = summary
        study["benchmarks"][benchmark] = {"windows": table, "missing": missing}
    return study
