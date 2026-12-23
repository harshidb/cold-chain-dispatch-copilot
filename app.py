"""Streamlit console. Run with: streamlit run app.py"""
import hmac
import json
import os
import uuid

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from langchain_core.exceptions import ModelAuthenticationError, ModelRateLimitError

load_dotenv()

from src.agent import build_agent  # noqa: E402  (needs .env loaded first)
from src.db import FLEET_DB, read_audit, read_fleet, write_audit  # noqa: E402
from src.metrics import assess_shipment  # noqa: E402
from src.seed import seed  # noqa: E402

st.set_page_config(page_title="Cold-Chain Dispatch Copilot", page_icon="🧊", layout="wide")


@st.cache_resource(show_spinner=False)  # runs once, so two first visitors cannot seed at the same time
def ensure_data() -> None:
    if not FLEET_DB.exists():
        seed()


ensure_data()

agent = st.cache_resource(build_agent, show_spinner=False)
state = st.session_state
state.setdefault("session_id", str(uuid.uuid4()))
state.setdefault("history", [])


def show_step(step: dict) -> None:
    with st.expander(f"{step['kind']}: {step['tool']}"):
        st.code(step["content"], language=None)


def run_agent(prompt: str) -> tuple[str, list[dict]]:
    steps, answer = [], ""

    def record(kind: str, tool: str, content: str) -> None:
        steps.append({"kind": kind, "tool": tool, "content": content})
        write_audit(state.session_id, kind, content, tool)
        show_step(steps[-1])

    write_audit(state.session_id, "Prompt", prompt)
    config = {"configurable": {"thread_id": state.session_id}, "recursion_limit": 25}
    for update in agent().stream({"messages": [("user", prompt)]}, config, stream_mode="updates"):
        for node, output in update.items():
            for message in output["messages"]:
                if node == "tools":
                    record("Result", message.name, message.text)
                    continue
                for call in message.tool_calls:
                    record("Call", call["name"], json.dumps(call["args"], indent=2))
                if not message.tool_calls:
                    answer = message.text or "The model returned no answer. Try rephrasing the question."
    write_audit(state.session_id, "Answer", answer)
    return answer, steps


st.title("Cold-Chain Dispatch Copilot")
fleet_tab, chat_tab, audit_tab = st.tabs(["Fleet", "Copilot", "Audit log"])

with fleet_tab:
    columns, rows = read_fleet("SELECT * FROM latest_status")
    fleet = pd.DataFrame(rows, columns=columns)
    checks = pd.DataFrame([assess_shipment(s) for s in fleet["shipment_id"]])
    fleet = fleet.merge(checks.drop(columns="cargo_class"), on="shipment_id")
    order = ["CRITICAL", "MAJOR", "MINOR", "NONE"]
    kpis = {
        "Breach-free shipments": f"{(fleet['severity'] == 'NONE').mean():.0%}",
        "Average time in range": f"{fleet['time_in_range_pct'].mean():.1f}%",
        "Critical breaches": int((fleet["severity"] == "CRITICAL").sum()),
        "Tier 2 escalations": int(fleet["escalate_to_tier_2"].sum()),
        "Port diversions": int(fleet["divert_from_port"].sum()),
    }
    for col, (label, value) in zip(st.columns(len(kpis)), kpis.items()):
        col.metric(label, value)
    fleet = fleet.sort_values("severity", key=lambda s: s.map(order.index))
    st.dataframe(
        fleet[["shipment_id", "cargo", "cargo_class", "origin", "destination", "severity",
               "latest_c", "minutes_out_of_range", "degree_minutes", "time_in_range_pct",
               "sensor_gap_minutes", "delay_minutes", "divert_from_port", "escalate_to_tier_2"]],
        hide_index=True,
    )
    picked = st.selectbox("Temperature history", fleet["shipment_id"])
    _, history = read_fleet(
        "SELECT recorded_at, temperature_c FROM readings WHERE shipment_id = ? ORDER BY recorded_at",
        (picked,),
    )
    chart = pd.DataFrame(history, columns=["Time (UTC)", "°C"])
    chart["Time (UTC)"] = pd.to_datetime(chart["Time (UTC)"])
    st.line_chart(chart, x="Time (UTC)", y="°C")
    st.caption("All shipment data is synthetic.")

with chat_tab:
    for turn in state.history:
        with st.chat_message(turn["role"]):
            for step in turn.get("steps", []):
                show_step(step)
            st.markdown(turn["content"])

    if prompt := st.chat_input("Which shipments need action right now?"):
        state.history.append({"role": "user", "content": prompt})
        st.chat_message("user").markdown(prompt)
        with st.chat_message("assistant"):
            try:
                with st.spinner("Checking the fleet..."):
                    answer, steps = run_agent(prompt)
            except Exception as e:  # missing key, provider outage, step limit
                write_audit(state.session_id, "Error", repr(e))
                # A failed run can leave an unanswered tool call in the thread, so start a new one.
                state.session_id = str(uuid.uuid4())
                if not os.getenv("GEMINI_API_KEY"):
                    reason = "GEMINI_API_KEY is not set. Add it to .env and restart the app."
                elif isinstance(e, ModelRateLimitError) and "PerDay" in str(e):
                    reason = "Gemini's daily request limit was reached. It resets at midnight Pacific time."
                elif isinstance(e, ModelRateLimitError):
                    reason = "Gemini's rate limit was reached. Wait a minute and try again."
                elif "503 UNAVAILABLE" in str(e):
                    reason = "Gemini is overloaded. Try again later, or set another GEMINI_MODEL in .env."
                elif isinstance(e, ModelAuthenticationError) or "API key not valid" in str(e):
                    reason = "Gemini rejected the API key. Check GEMINI_API_KEY in .env."
                else:
                    reason = f"{type(e).__name__}. The audit log has the details."
                st.error(f"The copilot could not answer. {reason} The Fleet tab still works.")
            else:
                st.markdown(answer)
                state.history.append({"role": "assistant", "content": answer, "steps": steps})

with audit_tab:
    password = os.getenv("AUDIT_PASSWORD")
    if not password:
        st.info("Set AUDIT_PASSWORD in .env to enable this tab.")
    else:
        entered = st.text_input("Audit password", type="password")
        if entered and hmac.compare_digest(entered.encode(), password.encode()):
            columns, rows = read_audit()
            st.dataframe(pd.DataFrame(rows, columns=columns), hide_index=True)
        elif entered:
            st.error("Wrong password.")
