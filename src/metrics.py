"""Shipment and fleet metrics. Thresholds mirror sections 1, 2, 6, 7 and 9 of the SOP."""
import math
from datetime import datetime

# cargo class: (min, max, hard low, hard high) in °C
LIMITS = {
    "FRESH": (0.0, 4.0, -2.0, 10.0),
    "FROZEN": (-25.0, -18.0, -math.inf, -5.0),
    "PRODUCE": (8.0, 14.0, 3.0, 25.0),
}
MAJOR_AFTER_MIN = 30
CRITICAL_AFTER_MIN = 120
GAP_AFTER_MIN = 30
PORT_DIVERT_ABOVE = 7.0
ESCALATE_DELAY_PROBABILITY_ABOVE = 0.65


def assess(cargo_class: str, readings: list[tuple[str, float]]) -> dict:
    """Temperature metrics from (ISO timestamp, °C) readings, oldest first."""
    if not readings:
        raise ValueError("no readings")
    low, high, hard_low, hard_high = LIMITS[cargo_class]
    times = [datetime.fromisoformat(t) for t, _ in readings]
    temps = [c for _, c in readings]
    gaps = [(b - a).total_seconds() / 60 for a, b in zip(times, times[1:])]
    degrees_out = [max(low - c, c - high, 0) for c in temps]

    # Each reading stands until the next one, so the newest adds no time yet.
    # Time inside a sensor gap is unknown: reported on its own, never counted as in or out.
    known = [(g, d) for g, d in zip(gaps, degrees_out) if g <= GAP_AFTER_MIN]
    known_minutes = sum(g for g, _ in known)
    minutes_out = sum(g for g, d in known if d)

    if min(temps) <= hard_low or max(temps) >= hard_high or minutes_out > CRITICAL_AFTER_MIN:
        severity = "CRITICAL"
    elif minutes_out > MAJOR_AFTER_MIN:
        severity = "MAJOR"
    else:
        severity = "MINOR" if any(degrees_out) else "NONE"

    return {
        "severity": severity,
        "currently_in_range": not degrees_out[-1],
        "allowed_range_c": [low, high],
        "latest_c": temps[-1],
        "min_c": min(temps),
        "max_c": max(temps),
        "minutes_out_of_range": round(minutes_out),
        "time_in_range_pct": round(100 * (1 - minutes_out / known_minutes), 1) if known_minutes else None,
        # How far out of range, times how long: separates a slight drift from real heat exposure.
        "degree_minutes": round(sum(g * d for g, d in known)),
        "sensor_gap_minutes": round(max((g for g in gaps if g > GAP_AFTER_MIN), default=0)),
    }


def assess_shipment(shipment_id: str) -> dict:
    from src.db import read_fleet

    _, found = read_fleet(
        "SELECT cargo_class, port_congestion_level, risk_classification, delay_probability "
        "FROM shipments WHERE shipment_id = ?", (shipment_id,))
    if not found:
        raise ValueError(f"unknown shipment {shipment_id!r}")
    cargo_class, congestion, risk, delay_probability = found[0]
    _, readings = read_fleet(
        "SELECT recorded_at, temperature_c FROM readings WHERE shipment_id = ? ORDER BY recorded_at",
        (shipment_id,))
    result = assess(cargo_class, readings)
    return {
        "shipment_id": shipment_id,
        "cargo_class": cargo_class,
        **result,
        "divert_from_port": congestion > PORT_DIVERT_ABOVE,
        "escalate_to_tier_2": result["severity"] == "CRITICAL"
        or (risk == "High Risk" and delay_probability > ESCALATE_DELAY_PROBABILITY_ABOVE),
    }
