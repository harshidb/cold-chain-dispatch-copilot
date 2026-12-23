"""Generate synthetic telemetry the way a legacy system would store it, then
publish a clean copy for the agent.

legacy.db  raw feed: cryptic names, Fahrenheit, -999 for sensor faults
fleet.db   clean data: the only database the agent can open
"""
import random
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
STEP_MIN = 10
READINGS = 72  # 12 hours
FAULT = -999.0

# id, cargo, class code, origin, destination, lat, lon, delay (min), delay probability,
# port congestion (0-10), risk, normal temp °C,
# event: {reading index: temp °C, or None for a sensor fault}
SHIPMENTS = [
    ("CC-1001", "Strawberries, cut", "R", "Oxnard", "Los Angeles", 34.16, -118.84, 0, 0.12, 3.1, "Low Risk", 2.2, {}),
    ("CC-1002", "Milk", "R", "Tulare", "Anaheim", 34.87, -118.89, 25, 0.31, 2.4, "Low Risk", 2.5,
     {i: 5.1 for i in range(50, 52)}),
    ("CC-1003", "Ground beef", "R", "Vernon", "San Diego", 33.80, -118.10, 95, 0.58, 5.2, "Moderate Risk", 2.4,
     {i: 6.8 for i in range(64, 72)}),
    ("CC-1004", "Salmon fillets", "R", "San Pedro", "Las Vegas", 34.90, -117.02, 40, 0.71, 4.8, "High Risk", 1.8,
     {i: 11.2 for i in range(56, 60)}),
    ("CC-1005", "Frozen shrimp", "F", "Long Beach", "Phoenix", 33.77, -118.19, 80, 0.62, 8.6, "Moderate Risk", -21.0, {}),
    ("CC-1006", "Ice cream", "F", "City of Industry", "Bakersfield", 34.60, -118.70, 15, 0.22, 2.0, "Low Risk", -21.0,
     {i: -14.5 for i in range(30, 46)}),
    ("CC-1007", "Avocados", "P", "Fallbrook", "Los Angeles", 33.62, -117.71, 10, 0.18, 3.7, "Low Risk", 10.5,
     {i: None for i in range(20, 26)}),
    ("CC-1008", "Bananas", "P", "Long Beach", "Riverside", 33.90, -117.80, 70, 0.79, 6.4, "High Risk", 12.0, {}),
]


def seed(data_dir: Path = DATA_DIR, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    start = now.replace(microsecond=0) - timedelta(minutes=STEP_MIN * (READINGS - 1))
    rng = random.Random(7)
    data_dir.mkdir(parents=True, exist_ok=True)

    raw = []
    for sid, *_, normal, event in SHIPMENTS:
        for i in range(READINGS):
            temp = event.get(i, normal + rng.uniform(-0.8, 0.8))
            fahrenheit = FAULT if temp is None else round(temp * 9 / 5 + 32, 2)
            ts = (start + timedelta(minutes=STEP_MIN * i)).strftime("%Y-%m-%d %H:%M:%S")
            raw.append((sid, ts, fahrenheit))

    legacy = sqlite3.connect(data_dir / "legacy.db")
    legacy.executescript("""
        DROP TABLE IF EXISTS TBL_SHP_MST;
        DROP TABLE IF EXISTS TBL_TELEM_RAW;
        CREATE TABLE TBL_SHP_MST (SHP_NO, PRD_DSC, STG_CLS_CD, ORG_TX, DST_TX, LAT_N, LON_N, DLY_MIN_N,
                                  DLY_PRB_DEC, PRT_CNG_LVL, RSK_CLS_TXT);
        CREATE TABLE TBL_TELEM_RAW (SHP_NO, TS_UTC, TMP_VAL_F);
    """)
    legacy.executemany("INSERT INTO TBL_SHP_MST VALUES (?,?,?,?,?,?,?,?,?,?,?)", [s[:11] for s in SHIPMENTS])
    legacy.executemany("INSERT INTO TBL_TELEM_RAW VALUES (?,?,?)", raw)
    legacy.commit()
    legacy.close()
    publish(data_dir)


def publish(data_dir: Path = DATA_DIR) -> None:
    """Clean legacy.db into fleet.db: readable names, Celsius, faults dropped."""
    fleet = sqlite3.connect(data_dir / "fleet.db")
    fleet.execute("ATTACH DATABASE ? AS legacy", (str(data_dir / "legacy.db"),))
    fleet.executescript(f"""
        BEGIN;
        DROP VIEW IF EXISTS latest_status;
        DROP TABLE IF EXISTS readings;
        DROP TABLE IF EXISTS shipments;
        CREATE TABLE shipments AS
            SELECT SHP_NO AS shipment_id, PRD_DSC AS cargo,
                   CASE STG_CLS_CD WHEN 'R' THEN 'FRESH' WHEN 'F' THEN 'FROZEN'
                                   WHEN 'P' THEN 'PRODUCE' END AS cargo_class,
                   ORG_TX AS origin, DST_TX AS destination,
                   LAT_N AS latitude, LON_N AS longitude, DLY_MIN_N AS delay_minutes,
                   DLY_PRB_DEC AS delay_probability, PRT_CNG_LVL AS port_congestion_level,
                   RSK_CLS_TXT AS risk_classification
            FROM legacy.TBL_SHP_MST;
        CREATE TABLE readings AS
            SELECT SHP_NO AS shipment_id, TS_UTC AS recorded_at,
                   ROUND((TMP_VAL_F - 32) * 5.0 / 9.0, 2) AS temperature_c
            FROM legacy.TBL_TELEM_RAW WHERE TMP_VAL_F <> {FAULT};
        CREATE INDEX idx_readings ON readings (shipment_id, recorded_at);
        CREATE VIEW latest_status AS
            SELECT s.*, r.recorded_at, r.temperature_c
            FROM shipments s JOIN readings r ON r.shipment_id = s.shipment_id
            WHERE r.recorded_at = (SELECT MAX(recorded_at) FROM readings
                                   WHERE shipment_id = s.shipment_id);
        COMMIT;
    """)
    fleet.close()


if __name__ == "__main__":
    seed()
    print(f"Seeded {len(SHIPMENTS)} synthetic shipments in {DATA_DIR}")
