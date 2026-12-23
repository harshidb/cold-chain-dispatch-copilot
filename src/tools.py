"""The four tools the agent can call."""
import json
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

import requests
from langchain_core.tools import tool
from sklearn.feature_extraction.text import TfidfVectorizer

from src.db import MAX_ROWS, read_fleet
from src.metrics import assess_shipment

SOP_DIR = Path(__file__).resolve().parent.parent / "sop"


@tool
def query_fleet(sql: str) -> str:
    """Run one read-only SQLite SELECT on the fleet database (max 50 rows returned).

    latest_status(shipment_id, cargo, cargo_class, origin, destination, latitude, longitude,
                  delay_minutes, delay_probability, port_congestion_level,
                  risk_classification, recorded_at, temperature_c)  -- one row per shipment
    readings(shipment_id, recorded_at, temperature_c)  -- 12 hours of history, UTC

    cargo_class is FRESH, FROZEN or PRODUCE. port_congestion_level runs 0-10.
    risk_classification is 'Low Risk', 'Moderate Risk' or 'High Risk'.
    """
    try:
        columns, rows = read_fleet(sql, max_rows=MAX_ROWS)
    except (sqlite3.Error, sqlite3.Warning) as e:
        return f"Query refused or failed: {e}"
    if not rows:
        return "No rows matched."
    return "\n".join([" | ".join(columns), *(" | ".join(map(str, r)) for r in rows)])


@tool
def assess_breach(shipment_id: str) -> str:
    """Metrics for one shipment: breach severity (NONE, MINOR, MAJOR, CRITICAL), time out of
    range, degree-minutes, and whether the SOP requires a port diversion or Tier 2 escalation.
    Always use this for those values; never work them out yourself."""
    try:
        return json.dumps(assess_shipment(shipment_id.strip().upper()))
    except ValueError as e:
        return f"Cannot assess: {e}"


@tool
def get_weather(latitude: float, longitude: float) -> str:
    """Current outside temperature and wind at a location, from Open-Meteo."""
    try:
        response = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={"latitude": latitude, "longitude": longitude,
                    "current": "temperature_2m,wind_speed_10m"},
            timeout=6,
        )
        response.raise_for_status()
        now = response.json()["current"]
        return f"Outside: {now['temperature_2m']}°C, wind {now['wind_speed_10m']} km/h ({now['time']} UTC)"
    except (requests.RequestException, KeyError, ValueError) as e:
        return f"Weather unavailable ({type(e).__name__}). Say so; do not guess."


@lru_cache(maxsize=1)
def _sop_index():
    sections = [
        (path.name, section.strip())
        for path in sorted(SOP_DIR.glob("*.md"))
        for section in re.split(r"^## ", path.read_text(encoding="utf-8"), flags=re.M)[1:]
    ]
    # ponytail: keyword TF-IDF is enough for a few SOP pages; use embeddings if the library grows.
    vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True)
    return sections, vectorizer, vectorizer.fit_transform(text for _, text in sections)


@tool
def search_sop(query: str) -> str:
    """Search the incident SOP. Returns the best matching sections with their citation."""
    sections, vectorizer, matrix = _sop_index()
    scores = (matrix @ vectorizer.transform([query]).T).toarray().ravel()
    best = [i for i in scores.argsort()[::-1][:3] if scores[i] > 0]
    if not best:
        return "No matching SOP section."
    return "\n\n".join(f"[{sections[i][0]} § {sections[i][1]}]" for i in best)


TOOLS = [query_fleet, assess_breach, get_weather, search_sop]
