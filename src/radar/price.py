from datetime import date
from typing import Protocol

import pandas as pd
from sqlalchemy import delete, select

from radar.db import price_bar


class PriceProvider(Protocol):
    def daily(self, ticker: str, start: date, end: date) -> pd.Series: ...


def as_series(dates, closes):
    return pd.Series(list(closes), index=pd.DatetimeIndex(list(dates)), dtype=float)


class DbPrices:
    def __init__(self, engine):
        self.engine = engine

    def daily(self, ticker, start, end):
        query = (select(price_bar.c.date, price_bar.c.close)
                 .where(price_bar.c.ticker == ticker, price_bar.c.date.between(start, end))
                 .order_by(price_bar.c.date))
        with self.engine.connect() as conn:
            found = conn.execute(query).all()
        return as_series([r.date for r in found], [r.close for r in found])


class YFinancePrices:
    def daily(self, ticker, start, end):
        import yfinance

        frame = yfinance.Ticker(ticker.replace(".", "-")).history(start=start, end=end, auto_adjust=True)
        if frame.empty:
            return as_series([], [])
        return as_series(frame.index.date, frame["Close"])


def store(engine, ticker, series):
    series = series.dropna()
    if series.empty:
        return 0
    with engine.begin() as conn:
        conn.execute(delete(price_bar).where(price_bar.c.ticker == ticker))
        conn.execute(price_bar.insert(), [
            {"ticker": ticker, "date": when.date(), "close": float(close)} for when, close in series.items()])
    return len(series)
