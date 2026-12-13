"""Our fix for fhir_vitals_search. Theirs returns the first 20 results and drops the rest."""

import requests

from eval.server import API_BASE

PAGE = 200  # what their other search tools ask for
LIMIT = 500  # one patient has 39,467 vitals, far more than the model can read


def search_all_vitals(args):
    query = {**args.model_dump(exclude_none=True), "_count": PAGE, "_format": "json"}
    if "/" in query.get("date", ""):  # start/end, which their version cannot express
        start, end = query["date"].split("/", 1)
        query["date"] = [f"ge{start}", f"le{end}"]
    bundle = page = requests.get(f"{API_BASE}Observation", params=query).json()
    while next_url := next((x["url"] for x in page.get("link", []) if x["relation"] == "next"), None):
        if len(bundle["entry"]) >= LIMIT:
            return f"Error: more than {LIMIT} results, none returned. Give date as start/end to narrow it."
        response = requests.get(next_url)
        response.raise_for_status()
        page = response.json()
        bundle["entry"] += page.get("entry", [])
    bundle.pop("link", None)  # nothing is left to fetch
    return bundle
