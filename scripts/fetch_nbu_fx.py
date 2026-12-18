"""Append NBU official exchange rates (first day of each month) to the dbt FX seed.

    uv run python scripts/fetch_nbu_fx.py 2027-01-01

Source: National Bank of Ukraine open data API (no key; robots.txt allows all). One request per
currency, rate-limited by the shared polite client.
"""

from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

from jobpulse.ingestion.http import PoliteClient

SEED = Path("dbt/jobpulse/seeds/fx_rates_monthly.csv")
URL = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange"
CURRENCIES = ("CAD", "CHF", "CZK", "DKK", "EUR", "GBP", "NOK", "PLN", "SEK", "USD")


def main(month: str) -> None:
    d = date.fromisoformat(month).replace(day=1)
    rows = list(csv.DictReader(SEED.open(encoding="utf-8")))
    if any(r["month"] == d.isoformat() for r in rows):
        raise SystemExit(f"{d} already in seed")
    new = [{"month": d.isoformat(), "currency": "UAH", "uah_per_unit": "1.0", "source": "identity"}]
    with PoliteClient() as client:
        for cur in CURRENCIES:
            data = client.get(
                URL, params={"valcode": cur, "date": d.strftime("%Y%m%d"), "json": ""}
            ).json()
            new.append({"month": d.isoformat(), "currency": cur, "uah_per_unit": str(data[0]["rate"]),
                        "source": f"NBU official rate on {d.isoformat()}"})  # fmt: skip
    with SEED.open("a", encoding="utf-8", newline="") as f:
        csv.DictWriter(
            f, fieldnames=["month", "currency", "uah_per_unit", "source"], lineterminator="\n"
        ).writerows(new)


if __name__ == "__main__":
    main(sys.argv[1])
