import os
import pandas as pd
import streamlit as st
from supabase import create_client

st.set_page_config(page_title="SEC Whale Tracker", layout="wide")


@st.cache_resource
def get_supabase():
    return create_client(
        os.environ["SUPABASE_URL"].strip(),
        os.environ["SUPABASE_KEY"].strip(),
    )


supabase = get_supabase()


def _fetch_rows(table: str, order_col: str | None = None, desc: bool = True, limit: int = 500):
    query = supabase.table(table).select("*")
    if order_col:
        query = query.order(order_col, desc=desc)
    res = query.limit(limit).execute()
    return res.data or []


investors = _fetch_rows("investors", order_col="name", desc=False, limit=100)
investor_df = pd.DataFrame(investors)

with st.sidebar:
    st.header("Filters")
    selected_cik = None
    if not investor_df.empty and "cik" in investor_df.columns:
        label_map = {
            f"{row.get('name', row['cik'])} ({row['cik']})": row["cik"]
            for _, row in investor_df.iterrows()
        }
        options = ["All Investors"] + list(label_map.keys())
        choice = st.selectbox("Investor", options)
        if choice != "All Investors":
            selected_cik = label_map[choice]

st.title("SEC Whale Tracker")

tab_13f, tab_13d, tab_13g, tab_form4, tab_briefs, tab_investors = st.tabs([
    "13F Holdings",
    "Schedule 13D / 13D/A",
    "Schedule 13G / 13G/A",
    "Form 4 Insiders",
    "AI Briefs",
    "Investors",
])

with tab_13f:
    holdings_query = supabase.table("holdings_snapshots").select("*")
    if selected_cik:
        holdings_query = holdings_query.eq("cik", selected_cik)
    holdings = holdings_query.order("period_end", desc=True).limit(1000).execute().data or []

    if holdings:
        df_13f = pd.DataFrame(holdings)
        latest_period = df_13f["period_end"].max() if "period_end" in df_13f.columns else "—"

        c1, c2, c3 = st.columns(3)
        c1.metric("Tracked Investors", len(investor_df) if not investor_df.empty else df_13f["cik"].nunique())
        c2.metric("Snapshot Rows", len(df_13f))
        c3.metric("Latest Period", str(latest_period))

        if {"issuer", "value_usd"}.issubset(df_13f.columns):
            latest_df = df_13f[df_13f["period_end"] == latest_period] if "period_end" in df_13f.columns else df_13f
            chart_df = (
                latest_df.groupby("issuer", as_index=False)["value_usd"]
                .sum()
                .sort_values("value_usd", ascending=False)
                .head(20)
            )
            st.subheader("Top Holdings by Reported Value")
            st.bar_chart(chart_df.set_index("issuer")["value_usd"])

        st.dataframe(df_13f, use_container_width=True)
    else:
        st.info("No 13F holdings found in Supabase yet.")

with tab_13d:
    rows = (
        supabase.table("beneficial_ownership_filings")
        .select("*")
        .in_("form_type", ["SCHEDULE 13D", "SCHEDULE 13D/A"])
        .order("filing_date", desc=True)
        .limit(200)
        .execute()
        .data
        or []
    )
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True)
    else:
        st.info("No Schedule 13D / 13D/A filings in Supabase yet.")

with tab_13g:
    rows = (
        supabase.table("beneficial_ownership_filings")
        .select("*")
        .in_("form_type", ["SCHEDULE 13G", "SCHEDULE 13G/A"])
        .order("filing_date", desc=True)
        .limit(200)
        .execute()
        .data
        or []
    )
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True)
    else:
        st.info("No Schedule 13G / 13G/A filings in Supabase yet.")

with tab_form4:
    rows = (
        supabase.table("form4_transactions")
        .select("*")
        .order("filing_date", desc=True)
        .limit(300)
        .execute()
        .data
        or []
    )
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True)
    else:
        st.info("No Form 4 transactions in Supabase yet.")

with tab_briefs:
    briefs = _fetch_rows("agent_briefs", order_col="created_at", desc=True, limit=50)
    if briefs:
        for b in briefs:
            title = b.get("title") or b.get("investor_name") or b.get("cik") or "AI Brief"
            body = b.get("summary") or b.get("brief") or b.get("content") or ""
            with st.expander(str(title), expanded=False):
                st.write(body)
    else:
        st.info("No AI briefs found in Supabase yet.")

with tab_investors:
    if not investor_df.empty:
        st.dataframe(investor_df, use_container_width=True)
    else:
        st.info("No investors found in Supabase yet.")
