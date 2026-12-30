import os
import pandas as pd
import plotly.express as px
import streamlit as st
from supabase import create_client

st.set_page_config(
    page_title="Whale 13F Tracker",
    page_icon="🐋",
    layout="wide",
)


@st.cache_resource
def get_db():
    url = (st.secrets.get("SUPABASE_URL") or os.environ.get("SUPABASE_URL") or "").strip()
    key = (st.secrets.get("SUPABASE_KEY") or os.environ.get("SUPABASE_KEY") or "").strip()
    if not url or not key:
        st.error("Missing SUPABASE_URL or SUPABASE_KEY in Streamlit Secrets.")
        st.stop()
    return create_client(url, key)


@st.cache_data(ttl=300)
def load_investors():
    db = get_db()
    res = db.table("investors").select("*").order("name").execute()
    return pd.DataFrame(res.data or [])


@st.cache_data(ttl=300)
def load_snapshots(cik: str | None = None):
    db = get_db()
    query = db.table("holdings_snapshots").select("*")
    if cik:
        query = query.eq("cik", cik)
    res = query.order("period_end", desc=True).limit(2000).execute()
    return pd.DataFrame(res.data or [])


@st.cache_data(ttl=300)
def load_briefs(cik: str | None = None):
    db = get_db()
    query = db.table("agent_briefs").select("*")
    if cik:
        query = query.eq("cik", cik)
    res = query.order("filing_date", desc=True).limit(25).execute()
    return pd.DataFrame(res.data or [])


st.title("🐋 Institutional 13F Whale Tracker")
st.caption("Automated SEC EDGAR 13F-HR snapshots, quarter-over-quarter diffs, and AI briefs.")

investors_df = load_investors()
if investors_df.empty:
    st.warning("No investors found in `investors`. Run your SQL seed or trigger the crawler.")
    st.stop()

# Sidebar filters
st.sidebar.header("Filters")
label_col = "name" if "name" in investors_df.columns else investors_df.columns[0]
investor_names = ["All Investors"] + investors_df[label_col].dropna().tolist()
selected_label = st.sidebar.selectbox("Investor", investor_names)

selected_cik = None
if selected_label != "All Investors" and "cik" in investors_df.columns:
    match = investors_df.loc[investors_df[label_col] == selected_label, "cik"]
    if not match.empty:
        selected_cik = match.iloc[0]

snapshots_df = load_snapshots(selected_cik)
briefs_df = load_briefs(selected_cik)

# Top metrics
col1, col2, col3 = st.columns(3)
col1.metric("Tracked Investors", len(investors_df))
col2.metric("Snapshot Rows", len(snapshots_df))

latest_period = "—"
if not snapshots_df.empty:
    for date_col in ("period_end", "report_date", "period_of_report", "filing_date", "created_at"):
        if date_col in snapshots_df.columns:
            vals = snapshots_df[date_col].dropna()
            if not vals.empty:
                latest_period = str(vals.max())[:10]
                break
col3.metric("Latest Period", latest_period)

# Tabs
tab_holdings, tab_briefs, tab_investors = st.tabs(
    ["Holdings & Charts", "AI Briefs", "Investors"]
)

with tab_holdings:
    if snapshots_df.empty:
        st.info(
            "No holdings snapshots yet. Push your repo, add GitHub Actions secrets, "
            "and run **Daily SEC 13F Crawler** to populate data."
        )
    else:
        value_col = next(
            (c for c in ("value_usd", "value", "market_value") if c in snapshots_df.columns),
            None,
        )
        name_col = next(
            (c for c in ("issuer", "issuer_name", "company_name", "security_name", "cusip") if c in snapshots_df.columns),
            None,
        )

        if value_col and name_col:
            df_plot = snapshots_df.copy()
            df_plot[value_col] = pd.to_numeric(df_plot[value_col], errors="coerce").fillna(0)
            top_holdings = (
                df_plot.groupby(name_col, as_index=False)[value_col]
                .sum()
                .sort_values(value_col, ascending=False)
                .head(20)
            )
            fig = px.bar(
                top_holdings,
                x=value_col,
                y=name_col,
                orientation="h",
                title="Top Holdings by Reported Value",
            )
            fig.update_layout(yaxis={"categoryorder": "total ascending"}, height=520)
            st.plotly_chart(fig, use_container_width=True)

        st.dataframe(snapshots_df, use_container_width=True, hide_index=True)

with tab_briefs:
    if briefs_df.empty:
        st.info("No AI briefs generated yet.")
    else:
        for _, row in briefs_df.iterrows():
            title = (
                row.get("title")
                or row.get("filing_date")
                or row.get("period_end")
                or row.get("cik")
                or "Brief"
            )
            with st.expander(str(title), expanded=True):
                body = (
                    row.get("summary_text")
                    or row.get("summary")
                    or row.get("content")
                    or row.get("brief")
                    or ""
                )
                st.markdown(str(body))

with tab_investors:
    st.dataframe(investors_df, use_container_width=True, hide_index=True)
