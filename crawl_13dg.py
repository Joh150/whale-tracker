import os
import pandas as pd
from edgar import get_filings, set_identity
from supabase import create_client

set_identity(os.environ.get("SEC_IDENTITY", "YourName your.email@example.com"))
supabase = create_client(
    os.environ["SUPABASE_URL"].strip(),
    os.environ["SUPABASE_KEY"].strip(),
)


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

    # Deduplicate within the batch on the unique conflict key
    deduped = {}
    for row in cleaned:
        acc = row.get("accession_number")
        if acc:
            deduped[acc] = row
    payload = list(deduped.values())

    for i in range(0, len(payload), 200):
        supabase.table("beneficial_ownership_filings").upsert(
            payload[i : i + 200], on_conflict="accession_number"
        ).execute()

    print(f"Upserted {len(payload)} Schedule 13D/13G filings.")
