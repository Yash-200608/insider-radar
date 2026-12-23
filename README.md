# Insider cluster-buy radar

![Python](https://img.shields.io/badge/python-3.12-blue) ![Tests](https://img.shields.io/badge/tests-54%20passing-brightgreen) ![License](https://img.shields.io/badge/license-TBD-lightgrey)

Flags clusters of open-market insider buys (Form 4 code P, officers and directors, 2 or more within 30 days),
studies returns after them, and shows both in FastAPI and Streamlit on PostgreSQL.

![The dashboard: recent clusters and the event study](docs/dashboard.gif)

## How it works

```mermaid
flowchart LR
    A[SEC bulk data sets] --> C[(PostgreSQL)]
    B[EDGAR Form 4] --> C
    D[yfinance prices] --> C
    C --> E[Cluster finder]
    E --> F[Event study]
    E --> G[FastAPI] --> H[Streamlit dashboard]
    F --> G
```

## What it found

![Clusters found per year](docs/clusters_per_year.png)

![Mean abnormal return after cluster buys, against placebo dates](docs/returns.png)

Read the chart with care. It shows the market model. Over one session the effect stands out from placebo dates with both methods. Over 20 sessions it is borderline with the market model and disappears with the simpler market-adjusted method, and over 60 and 120 sessions it is not distinguishable from placebo. The universe also has survivorship bias (see Limits). This is not investment advice.

## Setup

    uv sync --extra prices
    .venv\Scripts\python scripts\db.py start
    .venv\Scripts\radar migrate

`scripts\db.py` runs a private PostgreSQL 16 cluster in `.pgdata` on port 5446 and writes its password to `.env`.
Stop it with `.venv\Scripts\python scripts\db.py stop`.

## Load data

SEC requires a contact in the User-Agent:

    $env:SEC_USER_AGENT = "Your Name your@address"
    .venv\Scripts\radar universe
    .venv\Scripts\radar ingest-bulk --from-year 2006
    .venv\Scripts\radar ingest-edgar --until 2005-12-31
    .venv\Scripts\radar ingest-edgar --since 2026-10-01
    .venv\Scripts\radar prices

Set `--since` to the first day of the first quarter that `ingest-bulk` reports as unpublished.

## Run

    .venv\Scripts\uvicorn radar.api:app_from_env --factory
    .venv\Scripts\streamlit run dashboard\app.py

## Test

    .venv\Scripts\python -m pytest

## What the numbers mean

- A cluster's signal time is the moment the second insider's buy became public, not the trade date.
- Day 0 is the first session whose 16:00 ET close follows the signal. Early-close days are treated as full days.
- A window of N is the sum of abnormal returns over sessions 0 to N-1. Day 0 starts at the previous close,
  so it can include movement from before the filing.
- The market model is estimated on sessions -250 to -30 and needs at least 100 of them.
- `min_buy_value` in `configs/default.yaml` (10,000 dollars) sets the smaller of two views. It adds up one
  insider's buys on one day. Buys with an unknown value are left out of that view. The study shows both views,
  and the dashboard checkbox applies the minimum to clusters and timelines. The amount was chosen after
  looking at the data.
- A value is unknown when the filed price is zero, missing, or over 10 times the company's other filed prices
  within a year without the market price to back it.
- A one-day rise above 400% is treated as a broken price series. Windows that contain it are reported as
  `price_break` and left out of the averages.
- EDGAR acceptance times are read as Eastern time. If they are really UTC, this delays some signals by a session
  and never moves one earlier.

## Limits

- The universe holds only companies with at least one insider buy in the last five years, with public float
  between 300 million and 10 billion dollars. Results do not generalise to all companies.
- `yfinance` often lacks delisted tickers, and a reused ticker can return another company's prices.
- Overlapping events are correlated, so intervals are likely too narrow.
- Filings before mid-2003 are mostly not in XML and are not loaded.
- 10b5-1 trades are included; the flag exists only from 2023.
