import os
import pandas as pd
import streamlit as st
from supabase import create_client

@st.cache_resource
def get_supabase():
    return create_client(
        os.environ["SUPABASE_URL"].strip(),
        os.environ["SUPABASE_KEY"].strip(),
    )

supabase = get_supabase()

tab_13f, tab_13d, tab_13g, tab_form4, tab_briefs, tab_investors = st.tabs([
    "13F Holdings",
    "Schedule 13D / 13D/A",
    "Schedule 13G / 13G/A",
    "Form 4 Insiders",
    "AI Briefs",
    "Investors",
])

with tab_13d:
    rows = (
        supabase.table("beneficial_ownership_filings")
        .select("*")
        .in_("form_type", ["SCHEDULE 13D", "SCHEDULE 13D/A"])
        .order("filing_date", desc=True)
        .limit(200)
        .execute()
        .data
    )
    st.dataframe(pd.DataFrame(rows), use_container_width=True)

with tab_13g:
    rows = (
        supabase.table("beneficial_ownership_filings")
        .select("*")
        .in_("form_type", ["SCHEDULE 13G", "SCHEDULE 13G/A"])
        .order("filing_date", desc=True)
        .limit(200)
        .execute()
        .data
    )
    st.dataframe(pd.DataFrame(rows), use_container_width=True)

with tab_form4:
    rows = (
        supabase.table("form4_transactions")
        .select("*")
        .order("filing_date", desc=True)
        .limit(300)
        .execute()
        .data
    )
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True)
    else:
        st.info("No Form 4 transactions in Supabase yet.")
