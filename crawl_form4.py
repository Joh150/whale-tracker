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


def _pick(row: dict, *keys):
    for k in keys:
        if k in row and row[k] is not None and not (isinstance(row[k], float) and pd.isna(row[k])):
            v = str(row[k]).strip()
            if v != "":
                return row[k]
    return None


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
        ticker_count = 0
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

                    df = None
                    if hasattr(form4, "to_dataframe"):
                        df = form4.to_dataframe()
                    if df is None or (isinstance(df, pd.DataFrame) and df.empty):
                        mt = getattr(form4, "market_trades", None)
                        df = mt if isinstance(mt, pd.DataFrame) else None

                    if df is None or df.empty:
                        continue

                    for t in df.to_dict(orient="records"):
                        shares_raw = _pick(t, "shares", "Shares", "transaction_shares", "Shares Traded")
                        shares = pd.to_numeric(shares_raw, errors="coerce")
                        if pd.isna(shares) or shares == 0:
                            continue

                        price_raw = _pick(
                            t,
                            "price_per_share",
                            "Price",
                            "price",
                            "transaction_price_per_share",
                        )
                        price = pd.to_numeric(price_raw, errors="coerce")

                        code = str(_pick(t, "transaction_code", "Code", "code", "Transaction Code") or "")
                        ad = str(_pick(t, "acquired_disposed", "Acquired/Disposed", "ad", "A/D") or "")
                        tx_date = _pick(t, "transaction_date", "Date", "date", "Transaction Date")
                        row_owner = str(_pick(t, "owner_name", "Insider", "reporting_owner") or owner_name)

                        rows.append({
                            "accession_number": str(filing.accession_no),
                            "ticker": ticker,
                            "filing_date": str(filing.filing_date),
                            "transaction_date": str(tx_date)[:10] if tx_date else None,
                            "owner_name": row_owner,
                            "owner_cik": owner_cik,
                            "is_director": is_director,
                            "is_officer": is_officer,
                            "transaction_code": code,
                            "shares": float(shares),
                            "price_per_share": None if pd.isna(price) else float(price),
                            "acquired_disposed": ad,
                        })
                        ticker_count += 1
                except Exception as exc:
                    print(f"Skipping Form 4 {ticker} {getattr(filing, 'accession_no', '')}: {exc}")
            print(f"{ticker}: parsed {ticker_count} transaction rows")
        except Exception as exc:
            print(f"Skipping ticker {ticker}: {exc}")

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
