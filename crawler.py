import os
import time
import pandas as pd
from edgar import Company, set_identity
from supabase import create_client
from google import genai

# 1. Authenticate
set_identity(os.environ.get("SEC_IDENTITY", "YourName your.email@example.com"))
supabase_url = os.environ["SUPABASE_URL"].strip()
supabase_key = os.environ["SUPABASE_KEY"].strip()
supabase = create_client(supabase_url, supabase_key)
gemini_api_key = os.environ.get("GEMINI_API_KEY")
ai_client = genai.Client(api_key=gemini_api_key.strip()) if gemini_api_key else None


def clean_13f_df(filing_obj):
    df = filing_obj.holdings[["Issuer", "Cusip", "SharesPrnAmount", "Value"]].copy()
    # Combine duplicate CUSIP rows (crucial for combination reports like Temasek/Berkshire)
    df = df.groupby(["Cusip", "Issuer"], as_index=False).sum()
    return df


def get_period_end(filing_obj, filing):
    period = (
        getattr(filing_obj, "report_period", None)
        or getattr(filing_obj, "report_date", None)
        or getattr(filing, "report_date", None)
        or getattr(filing, "filing_date", None)
    )
    return str(period)


def classify_action(row):
    if row["SharesPrnAmount_prev"] == 0 and row["SharesPrnAmount_curr"] > 0:
        return "NEW BUY"
    if row["SharesPrnAmount_curr"] == 0 and row["SharesPrnAmount_prev"] > 0:
        return "SOLD OUT"
    if row["Share_Change"] > 0:
        return "ADDED"
    if row["Share_Change"] < 0:
        return "TRIMMED"
    return "HELD"


def summarize_moves(name, filing_date, df):
    if not ai_client:
        return None
    moves = df[df["Action"].isin(["NEW BUY", "ADDED", "TRIMMED", "SOLD OUT"])].head(12)
    prompt = (
        f"You are an institutional equity analyst. Summarize the top portfolio moves "
        f"from {name}'s latest 13F-HR filed on {filing_date} in 3 concise bullet points. "
        f"Focus on new buys, complete exits, and biggest weight changes.\n\n"
        f"{moves[['Issuer', 'Action', 'Value_curr', 'Pct_Portfolio', 'Share_Change']].to_string(index=False)}"
    )
    resp = ai_client.models.generate_content(model="gemini-2.5-flash-lite", contents=prompt)
    return resp.text


def run_crawler():
    investors = supabase.table("investors").select("*").eq("is_active", True).execute().data

    for inv in investors:
        cik = inv["cik"]
        name = inv["name"]
        last_date = inv["last_filing_date"]
        print(f"Checking {name} ({cik})...")

        try:
            company = Company(cik)
            filings = company.get_filings(form="13F-HR")
            if len(filings) < 2:
                print(f"  Skipping {name}: fewer than 2 filings.")
                continue

            latest_filing = filings[0]
            filing_date = str(latest_filing.filing_date)

            # Skip if already processed
            if last_date and filing_date <= last_date:
                print(f"  No new filing (latest: {filing_date}).")
                continue

            latest_obj = latest_filing.obj()
            prev_obj = filings[1].obj()
            period_end = get_period_end(latest_obj, latest_filing)

            df_curr = clean_13f_df(latest_obj)
            df_prev = clean_13f_df(prev_obj)

            total_val = df_curr["Value"].sum()
            df_curr["Pct_Portfolio"] = (df_curr["Value"] / total_val) * 100 if total_val > 0 else 0

            merged = pd.merge(df_curr, df_prev, on="Cusip", how="outer", suffixes=("_curr", "_prev"))
            merged["Issuer"] = merged["Issuer_curr"].fillna(merged["Issuer_prev"])
            for col in ["SharesPrnAmount_curr", "SharesPrnAmount_prev", "Value_curr", "Value_prev", "Pct_Portfolio"]:
                merged[col] = merged[col].fillna(0)

            merged["Share_Change"] = merged["SharesPrnAmount_curr"] - merged["SharesPrnAmount_prev"]
            merged["Action"] = merged.apply(classify_action, axis=1)
            merged = merged.sort_values(by="Pct_Portfolio", ascending=False)

            # Build rows for Supabase upsert
            rows = []
            for _, r in merged.iterrows():
                rows.append({
                    "cik": cik,
                    "period_end": period_end,
                    "cusip": str(r["Cusip"]),
                    "issuer": str(r["Issuer"]),
                    "shares": float(r["SharesPrnAmount_curr"]),
                    "value_usd": float(r["Value_curr"]),
                    "pct_portfolio": float(r["Pct_Portfolio"]),
                    "share_change": float(r["Share_Change"]),
                    "action": r["Action"],
                })

            # Upsert in chunks of 500
            for i in range(0, len(rows), 500):
                supabase.table("holdings_snapshots").upsert(
                    rows[i : i + 500], on_conflict="cik,period_end,cusip"
                ).execute()

            # Generate and save AI summary brief
            summary = summarize_moves(name, filing_date, merged)
            if summary:
                supabase.table("agent_briefs").insert({
                    "cik": cik,
                    "filing_type": "13F-HR",
                    "filing_date": filing_date,
                    "summary_text": summary,
                }).execute()

            # Update last_filing_date
            supabase.table("investors").update({"last_filing_date": filing_date}).eq("cik", cik).execute()
            print(f"  Updated {name}: {len(rows)} rows saved for {period_end}.")

        except Exception as e:
            print(f"  Error processing {name}: {e}")

        time.sleep(0.3)  # Stay well within SEC's 10 req/sec limit


if __name__ == "__main__":
    run_crawler()
