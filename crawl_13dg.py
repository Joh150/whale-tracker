from datetime import datetime, timezone
import os
import time
import pandas as pd
import requests
from edgar import get_filings, set_identity
from supabase import create_client

set_identity(os.environ.get("SEC_IDENTITY", "YourName your.email@example.com"))
supabase = create_client(
    os.environ["SUPABASE_URL"].strip(),
    os.environ["SUPABASE_KEY"].strip(),
)

OPENFIGI_URL = "https://api.openfigi.com/v3/mapping"


def _normalize_cusip(value: str | None) -> str:
    if not value:
        return ""
    cleaned = "".join(ch for ch in str(value).upper().strip() if ch.isalnum())
    return cleaned[:9] if len(cleaned) >= 9 else ""


def resolve_cusips_to_tickers(client, cusips: list[str]) -> dict[str, str]:
    normalized = sorted({c for c in (_normalize_cusip(x) for x in cusips) if c})
    if not normalized:
        print("OpenFIGI: 0 normalized CUSIPs found.")
        return {}

    ticker_map: dict[str, str] = {}

    # 1. Load cached mappings from Supabase
    for i in range(0, len(normalized), 200):
        chunk = normalized[i : i + 200]
        res = (
            client.table("cusip_ticker_map")
            .select("cusip,ticker")
            .in_("cusip", chunk)
            .execute()
        )
        for row in res.data or []:
            if row.get("cusip") and row.get("ticker"):
                ticker_map[row["cusip"]] = row["ticker"]

    missing = [c for c in normalized if c not in ticker_map]
    print(f"CUSIPs: {len(normalized)} total, {len(ticker_map)} cached, {len(missing)} uncached.")
    if not missing:
        return ticker_map

    # 2. Query OpenFIGI for uncached CUSIPs (with 429 retry/backoff)
    api_key = os.environ.get("OPENFIGI_API_KEY", "").strip()
    batch_size = 100 if api_key else 10
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-OPENFIGI-APIKEY"] = api_key

    cache_rows = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for i in range(0, len(missing), batch_size):
        chunk = missing[i : i + batch_size]
        jobs = [{"idType": "ID_CUSIP", "idValue": c} for c in chunk]

        results = None
        for attempt in range(3):
            try:
                resp = requests.post(OPENFIGI_URL, headers=headers, json=jobs, timeout=20)
                if resp.status_code == 429:
                    wait = int(resp.headers.get("Retry-After", 15 * (attempt + 1)))
                    print(f"OpenFIGI rate limited (429); sleeping {wait}s...")
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                results = resp.json()
                break
            except Exception as exc:
                print(f"OpenFIGI mapping error (attempt {attempt + 1}): {exc}")
                time.sleep(3 * (attempt + 1))

        if not isinstance(results, list):
            continue

        for cusip, item in zip(chunk, results):
            matches = (item or {}).get("data") or []
            chosen = next(
                (m for m in matches if m.get("ticker") and m.get("exchCode") == "US"),
                next((m for m in matches if m.get("ticker")), None),
            )
            ticker = (chosen or {}).get("ticker")
            if ticker:
                ticker_map[cusip] = ticker
            cache_rows.append({
                "cusip": cusip,
                "ticker": ticker,
                "exchange": (chosen or {}).get("exchCode"),
                "figi": (chosen or {}).get("figi"),
                "security_name": (chosen or {}).get("name"),
                "updated_at": now_iso,
            })

        if not api_key and i + batch_size < len(missing):
            time.sleep(6)

    # 3. Persist new mappings so future runs skip OpenFIGI
    for i in range(0, len(cache_rows), 200):
        client.table("cusip_ticker_map").upsert(
            cache_rows[i : i + 200], on_conflict="cusip"
        ).execute()

    print(f"OpenFIGI: upserted {len(cache_rows)} cache rows, resolved {len(ticker_map)} tickers.")
    return ticker_map


def run_13dg_crawler(limit: int = 100):
    filings = get_filings(form=["SCHEDULE 13D", "SCHEDULE 13G"])
    rows = []

    for filing in filings.head(limit):
        try:
            obj = filing.obj()
            if not obj:
                continue

            issuer_info = getattr(obj, "issuer_info", None)
            reporting_persons = getattr(obj, "reporting_persons", None) or []
            primary_person = reporting_persons[0] if reporting_persons else None

            purpose = None
            items = getattr(obj, "items", None)
            if items is not None:
                purpose = getattr(items, "item4_purpose_of_transaction", None)

            event_date = getattr(obj, "date_of_event", None)
            rows.append({
                "accession_number": str(filing.accession_no),
                "form_type": str(filing.form),
                "filing_date": str(filing.filing_date),
                "event_date": str(event_date) if event_date else None,
                "filer_cik": str(getattr(primary_person, "cik", "") or ""),
                "filer_name": str(getattr(primary_person, "name", "") or ""),
                "issuer_name": str(getattr(issuer_info, "name", "") or ""),
                "issuer_cusip": str(getattr(issuer_info, "cusip", "") or ""),
                "ticker": None,
                "total_shares": pd.to_numeric(getattr(obj, "total_shares", None), errors="coerce"),
                "total_percent": pd.to_numeric(getattr(obj, "total_percent", None), errors="coerce"),
                "purpose_text": str(purpose)[:4000] if purpose else None,
            })
        except Exception as exc:
            print(f"Skipping 13D/G {getattr(filing, 'accession_no', 'unknown')}: {exc}")

    cleaned = [
        {k: (None if pd.isna(v) else v) for k, v in r.items()}
        for r in rows
    ]

    deduped = {}
    for row in cleaned:
        acc = row.get("accession_number")
        if acc:
            deduped[acc] = row
    payload = list(deduped.values())

    cusip_map = resolve_cusips_to_tickers(
        supabase, [r.get("issuer_cusip") for r in payload]
    )
    for r in payload:
        c = _normalize_cusip(r.get("issuer_cusip"))
        r["ticker"] = cusip_map.get(c)

    for i in range(0, len(payload), 200):
        supabase.table("beneficial_ownership_filings").upsert(
            payload[i : i + 200], on_conflict="accession_number"
        ).execute()

    print(f"Upserted {len(payload)} Schedule 13D/13G filings.")


if __name__ == "__main__":
    run_13dg_crawler()
