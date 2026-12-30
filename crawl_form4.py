import os
import pandas as pd
from edgar import Company, set_identity
from supabase import create_client

set_identity(os.environ.get("SEC_IDENTITY", "YourName your.email@example.com"))
supabase = create_client(
    os.environ["SUPABASE_URL"].strip(),
    os.environ["SUPABASE_KEY"].strip(),
)


def _safe_bool(val):
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return False
    return bool(val)


def run_form4_crawler(filings_per_ticker: int = 10):
    res = (
        supabase.table("watchlist_tickers")
        .select("ticker")
        .eq("is_active", True)
        .execute()
    )
    tickers = [r["ticker"].strip().upper() for r in (res.data or []) if r.get("ticker")]
    if not tickers:
        print("No active watchlist tickers found.")
        return

    rows = []
    for ticker in tickers:
        try:
            filings = Company(ticker).get_filings(form="4")
            for filing in filings.head(filings_per_ticker):
                try:
                    form4 = filing.obj()
                    if not form4:
                        continue

                    owner_name = str(getattr(form4, "reporting_owner", "") or "")
                    owner_cik = str(getattr(form4, "reporting_owner_cik", "") or "")
                    is_director = _safe_bool(getattr(form4, "is_director", False))
                    is_officer = _safe_bool(getattr(form4, "is_officer", False))

                    txs = getattr(form4, "transactions", None)
                    if txs is None:
                        continue

                    # Support DataFrame or iterable of transaction objects
                    if isinstance(txs, pd.DataFrame):
                        records = txs.to_dict(orient="records")
                    else:
                        records = [t if isinstance(t, dict) else t.__dict__ for t in txs]

                    for t in records:
                        shares = pd.to_numeric(
                            t.get("shares") or t.get("transaction_shares"), errors="coerce"
                        )
                        if pd.isna(shares):
                            continue
                        price = pd.to_numeric(
                            t.get("price_per_share") or t.get("transaction_price_per_share"),
                            errors="coerce",
                        )
                        code = str(t.get("transaction_code") or t.get("code") or "")
                        ad = str(t.get("acquired_disposed") or t.get("ad") or "")
                        tx_date = t.get("transaction_date") or t.get("date")

                        rows.append({
                            "accession_number": str(filing.accession_no),
                            "ticker": ticker,
                            "filing_date": str(filing.filing_date),
                            "transaction_date": str(tx_date)[:10] if tx_date else None,
                            "owner_name": owner_name,
                            "owner_cik": owner_cik,
                            "is_director": is_director,
                            "is_officer": is_officer,
                            "transaction_code": code,
                            "shares": float(shares),
                            "price_per_share": None if pd.isna(price) else float(price),
                            "acquired_disposed": ad,
                        })
                except Exception as exc:
                    print(f"Skipping Form 4 {ticker} {getattr(filing, 'accession_no', '')}: {exc}")
        except Exception as exc:
            print(f"Skipping ticker {ticker}: {exc}")

    # Deduplicate batch on the unique key before upserting
    deduped = {}
    for r in rows:
        key = (
            r["accession_number"],
            r["ticker"],
            r["owner_name"],
            r["transaction_code"],
            r["shares"],
        )
        deduped[key] = r

    payload = list(deduped.values())
    for i in range(0, len(payload), 200):
        supabase.table("form4_transactions").upsert(
            payload[i : i + 200],
            on_conflict="accession_number,ticker,owner_name,transaction_code,shares",
        ).execute()

    print(f"Upserted {len(payload)} Form 4 transactions across {len(tickers)} tickers.")


if __name__ == "__main__":
    run_form4_crawler()