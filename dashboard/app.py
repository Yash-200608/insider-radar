import os

import httpx
import pandas as pd
import streamlit as st

API = os.environ.get("RADAR_API", "http://127.0.0.1:8000")


@st.cache_data(ttl=60, show_spinner=False)
def request(path, params):
    response = httpx.get(API + path, params=params, timeout=300)
    if response.status_code not in (200, 503):
        response.raise_for_status()
    return response.status_code, response.json()


def fetch(path, params=None):
    try:
        status, body = request(path, params)
    except httpx.HTTPStatusError as error:
        st.error(f"The API returned {error.response.status_code} for {path}")
        st.stop()
    except httpx.HTTPError:
        st.error(f"Cannot reach the API at {API}")
        st.stop()
    if status == 503:
        st.info(body["detail"])
        return None
    return body


def recent_clusters():
    least = st.number_input("Minimum insiders", min_value=2, value=2)
    page = fetch("/clusters", {"limit": 500, "min_insiders": least, "large_only": large_only})
    if not page or not page["items"]:
        st.info("No clusters yet. Load filings first.")
        return
    st.caption(f"Showing {len(page['items'])} of {page['total']} clusters")
    columns = ["signal_date", "ticker", "name", "first_trade", "insiders", "value", "unpriced_buys"]
    st.dataframe(pd.DataFrame(page["items"])[columns], hide_index=True)


def company_timeline():
    companies = fetch("/companies")
    if not companies:
        st.info("No companies loaded.")
        return
    chosen = st.selectbox("Company", companies, format_func=lambda c: f"{c['ticker']}  {c['name']}")
    company = fetch(f"/companies/{chosen['cik']}", {"large_only": large_only})
    if not company["buys"]:
        st.info("No matching open-market buys by officers or directors.")
        return
    buys = pd.DataFrame(company["buys"])
    daily = buys.assign(trade_date=pd.to_datetime(buys["trade_date"])).groupby("trade_date", as_index=False)["value"].sum()
    st.scatter_chart(daily, x="trade_date", y="value")
    st.dataframe(buys[["trade_date", "public_at", "insider_name", "value"]], hide_index=True)
    if company["clusters"]:
        st.subheader("Clusters")
        st.dataframe(pd.DataFrame(company["clusters"])[["signal_date", "first_trade", "insiders", "value"]],
                     hide_index=True)


def study_results(title, only_large):
    st.header(title)
    with st.spinner("Running the event study"):
        study = fetch("/study", {"large_only": only_large})
    if not study:
        return
    st.metric("Cluster events", study["events"])
    for note in study["notes"]:
        st.caption(note)
    for benchmark, result in study["benchmarks"].items():
        st.subheader(f"Cumulative abnormal return against {benchmark}")
        if result["missing"]:
            with st.expander(f"{len(result['missing'])} events with missing or partial prices"):
                st.dataframe(pd.DataFrame(result["missing"]), hide_index=True)
        rows = [{"sessions": int(window), "model": kind, **summary}
                for window, kinds in result["windows"].items() for kind, summary in kinds.items()]
        st.dataframe(pd.DataFrame(rows).sort_values(["sessions", "model"]), hide_index=True)


st.title("Insider cluster-buy radar")
large_only = st.checkbox("Ignore small buys in clusters and timelines")
first, second, third = st.tabs(["Recent clusters", "Company timeline", "Study"])
with first:
    recent_clusters()
with second:
    company_timeline()
with third:
    study_results("All buys", False)
    study_results("Small buys ignored", True)
