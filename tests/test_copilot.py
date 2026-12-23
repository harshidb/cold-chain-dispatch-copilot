import sqlite3
from contextlib import closing

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from src import db
from src.agent import build_agent
from src.metrics import assess, assess_shipment
from src.seed import seed
from src.tools import query_fleet, search_sop


@pytest.fixture(autouse=True)
def databases(tmp_path, monkeypatch):
    seed(tmp_path)
    monkeypatch.setattr(db, "FLEET_DB", tmp_path / "fleet.db")
    monkeypatch.setattr(db, "AUDIT_DB", tmp_path / "audit.db")
    return tmp_path


def series(*temps, step=10):
    return [(f"2026-01-01 {i * step // 60:02}:{i * step % 60:02}:00", t) for i, t in enumerate(temps)]


@pytest.mark.parametrize("temps, severity, minutes", [
    ([0.0, 4.0, 2.0], "NONE", 0),             # range limits are inclusive
    ([2, 5, 5, 5, 2], "MINOR", 30),           # exactly 30 minutes
    ([2, 5, 5, 5, 5, 2], "MAJOR", 40),
    ([2, *[5] * 12, 2], "MAJOR", 120),        # exactly 120 minutes
    ([2, *[5] * 13, 2], "CRITICAL", 130),
    ([2, 10.0, 2], "CRITICAL", 10),           # hard limit, however brief
    ([2, 2, 5], "MINOR", 0),                  # just left range
])
def test_severity(temps, severity, minutes):
    result = assess("FRESH", series(*temps))
    assert (result["severity"], result["minutes_out_of_range"]) == (severity, minutes)


def test_exposure_metrics():
    result = assess("FRESH", series(2, 6, 7, -1, 2))  # 2, 3 and 1 degrees out, 10 min each
    assert result["degree_minutes"] == 60
    assert result["time_in_range_pct"] == 25.0


def test_sensor_gap_is_reported_not_counted():
    result = assess("FRESH", series(5, 2, step=50))
    assert result["sensor_gap_minutes"] == 50
    assert result["minutes_out_of_range"] == 0
    assert result["time_in_range_pct"] is None


def test_seeded_fleet():
    expected = {  # severity, divert from port, escalate to tier 2
        "CC-1001": ("NONE", False, False), "CC-1002": ("MINOR", False, False),
        "CC-1003": ("MAJOR", False, False), "CC-1004": ("CRITICAL", False, True),
        "CC-1005": ("NONE", True, False), "CC-1006": ("CRITICAL", False, True),
        "CC-1007": ("NONE", False, False), "CC-1008": ("NONE", False, True),
    }
    for shipment, want in expected.items():
        got = assess_shipment(shipment)
        assert (got["severity"], got["divert_from_port"], got["escalate_to_tier_2"]) == want
    assert assess_shipment("CC-1007")["sensor_gap_minutes"] == 70


@pytest.mark.parametrize("sql", [
    "DELETE FROM readings",
    "WITH x AS (SELECT 1) DELETE FROM readings",
    "DROP TABLE shipments",
    "SELECT 1; DROP TABLE shipments",
    "PRAGMA writable_schema = 1",
    "SELECT * FROM TBL_TELEM_RAW",
    "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT COUNT(*) FROM n",
])
def test_agent_sql_is_refused(sql):
    assert query_fleet.invoke({"sql": sql}).startswith("Query refused")
    assert db.read_fleet("SELECT COUNT(*) FROM readings")[1][0][0] > 500


def test_agent_cannot_attach_legacy_db(databases):
    sql = f"ATTACH DATABASE '{databases / 'legacy.db'}' AS legacy"
    assert query_fleet.invoke({"sql": sql}).startswith("Query refused")


def test_slow_query_is_stopped(monkeypatch):
    monkeypatch.setattr(db, "QUERY_TIMEOUT_S", 0.1)
    sql = "SELECT COUNT(*) FROM readings a, readings b, readings c, readings d"
    assert "interrupted" in query_fleet.invoke({"sql": sql})


def test_audit_log_is_append_only():
    db.write_audit("s1", "Prompt", "hello")
    assert db.read_audit()[1][0][-1] == "hello"
    for sql in ("DELETE FROM audit_log", "UPDATE audit_log SET content = 'x'"):
        with closing(sqlite3.connect(db.AUDIT_DB)) as conn, pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)


@pytest.mark.parametrize("query, section", [
    ("port congestion diversion", "6. Port congestion"),
    ("response to a critical breach", "5. Response to a CRITICAL"),
    ("difference between tier 1 and tier 2 escalation", "8. Escalation tiers"),
    ("sensor stopped reporting gap", "9. Sensor gaps"),
])
def test_sop_search(query, section):
    assert search_sop.invoke({"query": query}).split("§ ")[1].startswith(section)


def test_agent_runs_tool_then_answers():
    class FakeModel(GenericFakeChatModel):
        def bind_tools(self, tools, **_):
            return self

    call = {"name": "assess_breach", "args": {"shipment_id": "cc-1004"}, "id": "1"}
    model = FakeModel(messages=iter([AIMessage("", tool_calls=[call]), AIMessage("Divert it.")]))
    result = build_agent(model).invoke(
        {"messages": [("user", "Is CC-1004 ok?")]}, {"configurable": {"thread_id": "t"}}
    )
    assert '"severity": "CRITICAL"' in result["messages"][-2].text
    assert result["messages"][-1].text == "Divert it."
