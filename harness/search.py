"""Our fixes for two of their search tools. Theirs return one page and silently drop the rest."""

from typing import Optional

import requests
from pydantic import BaseModel, Field

from eval.server import API_BASE

PAGE = 200  # what their other search tools ask for
VITALS_LIMIT = 500  # one patient has 39,467 vitals, far more than the model can read


# Their inputs without `category`: no medication on the server has one, so it always found nothing.
# This is a comment because a docstring here would be sent to the model.
class MedicationSearch(BaseModel):
    date: Optional[str] = Field(description="The medication administration date. Null for all dates")
    patient: str = Field(description="The FHIR patient ID.")


def search_all_medications(args):
    return fetch_all("MedicationRequest", args.model_dump(exclude_none=True))


def search_all_vitals(args):
    query = args.model_dump(exclude_none=True)
    if "/" in query.get("date", ""):  # start/end, which their version cannot express
        start, end = query["date"].split("/", 1)
        query["date"] = [f"ge{start}", f"le{end}"]
    return fetch_all("Observation", query, limit=VITALS_LIMIT)


def fetch_all(resource, query, limit=None):
    """Follow the server's "next" links and return every result as one bundle."""
    query = {**query, "_count": PAGE, "_format": "json"}
    bundle = page = requests.get(f"{API_BASE}{resource}", params=query).json()
    while next_url := next((x["url"] for x in page.get("link", []) if x["relation"] == "next"), None):
        if limit and len(bundle["entry"]) >= limit:
            return f"Error: more than {limit} results, none returned. Give date as start/end to narrow it."
        response = requests.get(next_url)
        response.raise_for_status()
        page = response.json()
        bundle["entry"] += page.get("entry", [])
    bundle.pop("link", None)  # nothing is left to fetch
    return bundle
