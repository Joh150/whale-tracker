import os
import pandas as pd
import streamlit as st
from supabase import create_client

st.set_page_config(page_title="SEC Whale Tracker", layout="wide")

DEFAULT_WATCHLIST = ["MSFT", "AMZN", "UBER", "META", "GOOGL"]


@st.cache_resource
def get_supabase():
    return create_client(
        os.environ["SUPABASE_URL"].strip(),
        os.environ["SUPABASE_KEY"].strip(),
    )


supabase = get_supabase()


def _normalize_cik(value: str | None) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return digits.lstrip("0")


def _fetch_rows(table: str, order_col: str | None = None, desc: bool = True, limit: int = 500):
    query = supabase.table(table).select("*")
    if order_col:
        query = query.order(order_col, desc=desc)
    res = query.limit(limit).execute()
    return res.data or []


@st.cache_data(ttl=300)
def _fetch_cusip_ticker_map() -> dict[str, str]:
    try:
        rows = (
            supabase.table("cusip_ticker_map")
            .select("cusip,ticker")
            .limit(5000)
            .execute()
            .data
            or []
        )
    except Exception:
        return {}
    return {
        str(r["cusip"]).strip().upper(): str(r["ticker"]).strip().upper()
        for r in rows
        if r.get("cusip") and r.get("ticker")
    }


@st.cache_data(ttl=300)
def _fetch_watchlist_tickers() -> list[str]:
    try:
        rows = (
            supabase.table("watchlist_tickers")
            .select("ticker,is_active")
            .eq("is_active", True)
            .execute()
            .data
            or []
        )
        tickers = sorted({str(r["ticker"]).strip().upper() for r in rows if r.get("ticker")})
        return tickers or DEFAULT_WATCHLIST
    except Exception:
        return DEFAULT_WATCHLIST


def _attach_tickers(df: pd.DataFrame) -> pd.DataFrame:
    cusip_lookup = _fetch_cusip_ticker_map()
    out = df.copy()
    norm_cusip = (
        out["issuer_cusip"]
        .fillna("")
        .astype(str)
        .str.upper()
        .str.replace(r"[^A-Z0-9]", "", regex=True)
        .str[:9]
        if "issuer_cusip" in out.columns
        else pd.Series("", index=out.index)
    )
    mapped = norm_cusip.map(cusip_lookup)
    if "ticker" in out.columns:
        existing = out["ticker"].fillna("").astype(str).str.strip().str.upper()
        out["ticker"] = existing.where(existing != "", mapped)
    else:
        out["ticker"] = mapped
    return out


def _apply_ownership_filters(
    df: pd.DataFrame,
    selected_cik: str | None,
    apply_cik_to_13dg: bool,
    watchlist_only: bool,
    watchlist_tickers: set[str],
    hide_unmapped: bool,
    ticker_query: str,
) -> pd.DataFrame:
    out = df.copy()

    if selected_cik and apply_cik_to_13dg and "filer_cik" in out.columns:
        target_cik = _normalize_cik(selected_cik)
        out = out[out["filer_cik"].map(_normalize_cik) == target_cik]

    ticker_series = (
        out["ticker"].fillna("").astype(str).str.strip().str.upper()
        if "ticker" in out.columns
        else pd.Series("", index=out.index)
    )

    if hide_unmapped:
        out = out[ticker_series != ""]
        ticker_series = ticker_series.loc[out.index]

    if watchlist_only:
        out = out[ticker_series.isin(watchlist_tickers)]
        ticker_series = ticker_series.loc[out.index]

    q = ticker_query.strip().upper()
    if q:
        issuer_series = (
            out["issuer_name"].fillna("").astype(str).str.upper()
            if "issuer_name" in out.columns
            else pd.Series("", index=out.index)
        )
        out = out[ticker_series.str.contains(q, regex=False) | issuer_series.str.contains(q, regex=False)]

    return out


investors = _fetch_rows("investors", order_col="name", desc=False, limit=100)
investor_df = pd.DataFrame(investors)
watchlist_list = _fetch_watchlist_tickers()
watchlist_set = set(watchlist_list)

with st.sidebar:
    st.header("Filters")
    selected_cik = None
    if not investor_df.empty and "cik" in investor_df.columns:
        label_map = {
            f"{row.get('name', row['cik'])} ({row['cik']})": str(row["cik"])
            for _, row in investor_df.iterrows()
        }
        options = ["All Investors"] + list(label_map.keys())
        choice = st.selectbox("Investor", options)
        if choice != "All Investors":
            selected_cik = label_map[choice]

    apply_cik_to_13dg = st.checkbox(
        "Filter 13D/13G by selected investor",
        value=False,
        disabled=selected_cik is None,
        help="Most 13D/13G filers are activist/small-cap funds outside the 13F whale list.",
    )
    watchlist_only = st.checkbox(
        "Watchlist tickers only (13D/13G)",
        value=False,
        help=f"Active watchlist: {', '.join(watchlist_list)}",
    )
    hide_unmapped = st.checkbox("Hide unmapped tickers (13D/13G)", value=False)
    ticker_query = st.text_input("Ticker or issuer search", placeholder="e.g. MSFT, OXLC").strip()

    st.caption(f"Watchlist: {', '.join(watchlist_list)}")

    st.divider()
    if st.button("Clear cache"):
        st.cache_data.clear()
        st.cache_resource.clear()
        st.rerun()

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
            latest_df = (
                df_13f[df_13f["period_end"] == latest_period]
                if "period_end" in df_13f.columns
                else df_13f
            )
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
        .limit(400)
        .execute()
        .data
        or []
    )
    if rows:
        df_13d = _attach_tickers(pd.DataFrame(rows))
        df_13d["total_shares_num"] = pd.to_numeric(df_13d.get("total_shares"), errors="coerce")
        df_13d["total_percent_num"] = pd.to_numeric(df_13d.get("total_percent"), errors="coerce")

        if "filer_cik" in df_13d.columns:
            df_13d["filer_cik_norm"] = df_13d["filer_cik"].map(_normalize_cik)
            grp_cik_col = "filer_cik_norm"
        else:
            grp_cik_col = None

        sort_cols = [c for c in [grp_cik_col, "issuer_cusip", "filing_date", "id"] if c and c in df_13d.columns]
        if sort_cols:
            df_13d = df_13d.sort_values(sort_cols)

        grp_cols = [c for c in [grp_cik_col, "issuer_cusip"] if c and c in df_13d.columns]
        if grp_cols:
            df_13d["prev_shares"] = df_13d.groupby(grp_cols)["total_shares_num"].shift(1)
            df_13d["share_delta"] = df_13d["total_shares_num"] - df_13d["prev_shares"]
            df_13d["pct_delta"] = df_13d["total_percent_num"] - df_13d.groupby(grp_cols)["total_percent_num"].shift(1)
        else:
            df_13d["share_delta"] = pd.NA
            df_13d["pct_delta"] = pd.NA

        def _signal(row):
            form = str(row.get("form_type") or "")
            shares = row.get("total_shares_num")
            if form == "SCHEDULE 13D":
                return "NEW / INITIAL"
            if pd.notna(shares) and shares == 0:
                return "EXIT / 0 SHARES (VERIFY)"
            delta = row.get("share_delta")
            if pd.notna(delta):
                if delta > 0:
                    return "ADD (INFERRED)"
                if delta < 0:
                    return "TRIM (INFERRED)"
            return "NO PRIOR FILING (VERIFY ITEM 4/5)"

        df_13d["signal"] = df_13d.apply(_signal, axis=1)
        df_13d = df_13d.sort_values("filing_date", ascending=False)

        df_13d = _apply_ownership_filters(
            df_13d,
            selected_cik=selected_cik,
            apply_cik_to_13dg=apply_cik_to_13dg,
            watchlist_only=watchlist_only,
            watchlist_tickers=watchlist_set,
            hide_unmapped=hide_unmapped,
            ticker_query=ticker_query,
        )

        preferred_cols = [
            "signal",
            "ticker",
            "form_type",
            "filing_date",
            "event_date",
            "filer_name",
            "issuer_name",
            "issuer_cusip",
            "total_shares",
            "share_delta",
            "total_percent",
            "pct_delta",
            "purpose_text",
        ]
        ordered_cols = [c for c in preferred_cols if c in df_13d.columns] + [
            c
            for c in df_13d.columns
            if c not in preferred_cols and not c.endswith("_num") and c not in {"prev_shares", "filer_cik_norm"}
        ]

        st.caption(
            "Tickers resolve from cusip_ticker_map (with CUSIP fallback). "
            "Signals on 13D/A are inferred from filing-to-filing share deltas—verify Item 4/5 for group changes, derivatives, or reclassifications."
        )
        if not df_13d.empty:
            st.dataframe(df_13d[ordered_cols], use_container_width=True)
        else:
            st.info("No Schedule 13D / 13D/A filings match the current filters.")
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
        df_13g = _attach_tickers(pd.DataFrame(rows))
        df_13g = _apply_ownership_filters(
            df_13g,
            selected_cik=selected_cik,
            apply_cik_to_13dg=apply_cik_to_13dg,
            watchlist_only=watchlist_only,
            watchlist_tickers=watchlist_set,
            hide_unmapped=hide_unmapped,
            ticker_query=ticker_query,
        )
        if not df_13g.empty:
            st.dataframe(df_13g, use_container_width=True)
        else:
            st.info("No Schedule 13G / 13G/A filings match the current filters.")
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
        df_form4 = pd.DataFrame(rows)
        if watchlist_only and "ticker" in df_form4.columns:
            df_form4 = df_form4[df_form4["ticker"].astype(str).str.upper().isin(watchlist_set)]
        if ticker_query and "ticker" in df_form4.columns:
            df_form4 = df_form4[
                df_form4["ticker"].astype(str).str.upper().str.contains(ticker_query.upper(), regex=False)
            ]
        st.dataframe(df_form4, use_container_width=True)
    else:
        st.info("No Form 4 transactions in Supabase yet.")

with tab_briefs:
    briefs = _fetch_rows("agent_briefs", order_col="created_at", desc=True, limit=50)
    if briefs:
        cik_to_name = {}
        if not investor_df.empty and {"cik", "name"}.issubset(investor_df.columns):
            cik_to_name = {
                _normalize_cik(r["cik"]): str(r["name"])
                for _, r in investor_df.iterrows()
                if r.get("cik") and r.get("name")
            }

        for b in briefs:
            cik = str(b.get("cik") or "")
            inv_name = b.get("investor_name") or cik_to_name.get(_normalize_cik(cik)) or cik or "AI Brief"
            period = b.get("period_end") or b.get("filing_date") or ""
            title = b.get("title") or (f"{inv_name} — {period}" if period else inv_name)

            body = (
                b.get("summary")
                or b.get("brief")
                or b.get("brief_text")
                or b.get("brief_markdown")
                or b.get("content")
                or b.get("analysis")
                or b.get("report")
                or b.get("body")
            )

            with st.expander(str(title), expanded=False):
                if body:
                    st.markdown(str(body))
                else:
                    st.json(b)
    else:
        st.info("No AI briefs found in Supabase yet.")

with tab_investors:
    if not investor_df.empty:
        st.dataframe(investor_df, use_container_width=True)
    else:
        st.info("No investors found in Supabase yet.")
