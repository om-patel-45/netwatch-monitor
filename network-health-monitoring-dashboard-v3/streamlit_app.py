"""
streamlit_app.py
================
Network Health Monitoring Dashboard — Streamlit Web Application.
Designed for seamless deployment on Streamlit Community Cloud as well as local use.
"""

from __future__ import annotations

import csv
import io
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

from monitor_engine import (
    DEFAULT_TARGETS,
    is_valid_host_input,
    normalize_target_input,
    run_concurrent_sweep,
)

APP_DIR = Path(__file__).resolve().parent
CONFIG_FILE = APP_DIR / "targets.json"


# ---------------------------------------------------------------------------
# Persistence Helpers
# ---------------------------------------------------------------------------
def load_targets() -> list[dict[str, Any]]:
    if not CONFIG_FILE.exists():
        return [t.copy() for t in DEFAULT_TARGETS]
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return [t.copy() for t in DEFAULT_TARGETS]
        valid: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in raw:
            if isinstance(item, dict) and "name" in item and "host" in item:
                name = str(item["name"]).strip()
                host = str(item["host"]).strip()
                proto = str(item.get("protocol", "AUTO")).upper()
                port = int(item.get("port", 443))
                if name and host and host.lower() not in seen:
                    valid.append({"name": name, "host": host, "protocol": proto, "port": port})
                    seen.add(host.lower())
        return valid if valid else [t.copy() for t in DEFAULT_TARGETS]
    except (OSError, json.JSONDecodeError, ValueError):
        return [t.copy() for t in DEFAULT_TARGETS]


def save_targets(targets: list[dict[str, Any]]) -> None:
    try:
        CONFIG_FILE.write_text(json.dumps(targets, indent=2), encoding="utf-8")
    except OSError:
        # Streamlit Cloud containers can be ephemeral; session_state retains changes safely.
        pass


def get_host_stats(host: str) -> dict[str, Any]:
    stats_map: dict[str, dict[str, Any]] = st.session_state.setdefault("stats", {})
    if host not in stats_map:
        stats_map[host] = {"total": 0, "success": 0, "latencies": [], "timestamps": []}
    return stats_map[host]


def record_sweep_results(sweep_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for row in sweep_rows:
        host = row["host"]
        st_rec = get_host_stats(host)
        st_rec["total"] += 1
        if row["online"]:
            st_rec["success"] += 1
            st_rec["latencies"].append(row["latency_ms"])
        else:
            st_rec["latencies"].append(None)
        st_rec["timestamps"].append(row["last_check"].split(" ")[-1])

        # Keep rolling window of last 30 samples
        if len(st_rec["latencies"]) > 30:
            st_rec["latencies"] = st_rec["latencies"][-30:]
            st_rec["timestamps"] = st_rec["timestamps"][-30:]

        uptime_pct = round((st_rec["success"] / st_rec["total"]) * 100.0, 1) if st_rec["total"] > 0 else None
        item = dict(row)
        item["uptime_pct"] = uptime_pct
        item["checks"] = st_rec["total"]
        enriched.append(item)
    return enriched


def build_csv_report(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "name",
        "host",
        "protocol_mode",
        "method_used",
        "status",
        "latency_ms",
        "uptime_percent",
        "total_checks",
        "last_check",
        "diagnostic_detail",
    ])
    for r in rows:
        writer.writerow([
            r.get("name", ""),
            r.get("host", ""),
            r.get("protocol", "AUTO"),
            r.get("method", "—"),
            r.get("status", "WAITING"),
            "" if r.get("latency_ms") is None else f"{r['latency_ms']:.1f}",
            "" if r.get("uptime_pct") is None else f"{r['uptime_pct']:.1f}",
            r.get("checks", 0),
            r.get("last_check", ""),
            r.get("detail", ""),
        ])
    return buf.getvalue()


def latency_tier(latency_ms: float | None) -> str:
    if latency_ms is None:
        return "—"
    if latency_ms < 50:
        return "🟢 Excellent (<50ms)"
    if latency_ms < 150:
        return "🟡 Good (50–150ms)"
    return "🟠 High (>150ms)"


# ---------------------------------------------------------------------------
# Custom UI Styling
# ---------------------------------------------------------------------------
def inject_custom_css() -> None:
    st.markdown(
        """
        <style>
        /* Hero Header Banner */
        .hero-banner {
            background: linear-gradient(135deg, #0F172A 0%, #1E293B 60%, #1D4ED8 100%);
            padding: 1.5rem 1.8rem;
            border-radius: 14px;
            color: #FFFFFF;
            margin-bottom: 1.25rem;
            box-shadow: 0 8px 24px rgba(15, 23, 42, 0.12);
        }
        .hero-title {
            font-size: 1.65rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            margin: 0;
        }
        .hero-subtitle {
            color: #CBD5E1;
            font-size: 0.95rem;
            margin-top: 0.35rem;
            margin-bottom: 0;
        }
        .hero-badge {
            display: inline-block;
            background: rgba(16, 185, 129, 0.18);
            color: #6EE7B7;
            border: 1px solid rgba(16, 185, 129, 0.45);
            padding: 0.2rem 0.65rem;
            border-radius: 999px;
            font-size: 0.78rem;
            font-weight: 600;
            margin-bottom: 0.5rem;
        }
        /* KPI Metric Cards */
        div[data-testid="stMetric"] {
            background-color: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 12px;
            padding: 0.9rem 1.1rem;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
        }
        div[data-testid="stMetricLabel"] {
            font-weight: 600;
            color: #475569;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Main Application
# ---------------------------------------------------------------------------
def main() -> None:
    st.set_page_config(
        page_title="Network Health Monitoring Dashboard",
        page_icon="🌐",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_custom_css()

    # Initialize session state
    if "targets" not in st.session_state:
        st.session_state.targets = load_targets()
    if "latest_rows" not in st.session_state:
        st.session_state.latest_rows = []
    if "stats" not in st.session_state:
        st.session_state.stats = {}
    if "auto_run" not in st.session_state:
        st.session_state.auto_run = False
    if "initial_probe_done" not in st.session_state:
        st.session_state.initial_probe_done = False

    # Top Hero Banner
    st.markdown(
        """
        <div class="hero-banner">
            <div class="hero-badge">● MULTI-PROTOCOL HEALTH ENGINE (ICMP + TCP + HTTPS)</div>
            <h1 class="hero-title">Network Health Monitoring Dashboard</h1>
            <p class="hero-subtitle">
                Real-time concurrent host reachability, round-trip latency analytics, SLA uptime tracking, and diagnostic reporting
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Sidebar Controls
    with st.sidebar:
        st.header("⚙️ Monitoring Controls")

        timeout_sec = st.slider("Probe Timeout (seconds)", min_value=1, max_value=5, value=2)
        refresh_sec = st.selectbox("Auto-Refresh Interval", options=[5, 10, 15, 30, 60], index=1, format_func=lambda x: f"{x} seconds")

        col_btn1, col_btn2 = st.columns(2)
        with col_btn1:
            manual_sweep = st.button("↻ Check Now", type="primary", use_container_width=True)
        with col_btn2:
            if st.session_state.auto_run:
                if st.button("■ Stop Auto", use_container_width=True):
                    st.session_state.auto_run = False
                    st.rerun()
            else:
                if st.button("▶ Auto Live", use_container_width=True):
                    st.session_state.auto_run = True
                    st.rerun()

        if st.session_state.auto_run:
            st.success(f"Live auto-monitoring active (every {refresh_sec}s)")

        if st.button("🗑 Reset Session Statistics", use_container_width=True):
            st.session_state.stats = {}
            st.session_state.latest_rows = []
            st.session_state.initial_probe_done = False
            st.rerun()

        st.divider()
        st.subheader("➕ Add Monitored Host")
        with st.form("add_host_form", clear_on_submit=True):
            new_name = st.text_input("Display Name", placeholder="e.g., Quad9 DNS or OpenAI")
            new_host = st.text_input("Host / IP / URL", placeholder="e.g., 9.9.9.9 or https://example.com")
            c_proto, c_port = st.columns([2, 1])
            with c_proto:
                new_proto = st.selectbox(
                    "Probe Mode",
                    options=["AUTO", "HTTPS", "TCP", "ICMP"],
                    help="AUTO tries ICMP ping first and falls back to TCP handshake when cloud firewalls block ICMP.",
                )
            with c_port:
                new_port = st.number_input("Port", min_value=1, max_value=65535, value=443)

            add_submitted = st.form_submit_button("Add Target", use_container_width=True)
            if add_submitted:
                clean_name = new_name.strip()
                if not clean_name or not new_host.strip():
                    st.error("Please enter both a display name and a target.")
                elif not is_valid_host_input(new_host):
                    st.error("Invalid IPv4/IPv6 address, domain, or URL.")
                else:
                    norm_host, norm_proto, norm_port = normalize_target_input(new_host, new_proto, int(new_port))
                    if any(t["host"].lower() == norm_host.lower() for t in st.session_state.targets):
                        st.warning(f"'{norm_host}' is already being monitored.")
                    else:
                        st.session_state.targets.append({
                            "name": clean_name,
                            "host": norm_host,
                            "protocol": norm_proto,
                            "port": norm_port,
                        })
                        save_targets(st.session_state.targets)
                        st.session_state.initial_probe_done = False
                        st.success(f"Added {clean_name}")
                        st.rerun()

        if st.session_state.targets:
            st.subheader("➖ Remove Host")
            labels = [f"{t['name']} ({t['host']})" for t in st.session_state.targets]
            chosen_remove = st.selectbox("Select target to remove", options=labels, label_visibility="collapsed")
            if st.button("Remove Selected Target", use_container_width=True):
                idx = labels.index(chosen_remove)
                removed = st.session_state.targets.pop(idx)
                st.session_state.stats.pop(removed["host"], None)
                save_targets(st.session_state.targets)
                st.session_state.latest_rows = [
                    r for r in st.session_state.latest_rows if r["host"] != removed["host"]
                ]
                st.rerun()

    # Execute sweep automatically on first load, on manual button click, or during auto-refresh
    should_probe = (
        not st.session_state.initial_probe_done
        or manual_sweep
        or st.session_state.auto_run
    )
    if should_probe and st.session_state.targets:
        with st.spinner("Probing hosts concurrently..."):
            raw_results = run_concurrent_sweep(st.session_state.targets, timeout=timeout_sec)
            st.session_state.latest_rows = record_sweep_results(raw_results)
            st.session_state.initial_probe_done = True

    rows = st.session_state.latest_rows

    # Top KPI Summary Row
    total_hosts = len(rows)
    online_hosts = sum(1 for r in rows if r.get("online") is True)
    offline_hosts = sum(1 for r in rows if r.get("online") is False)
    valid_latencies = [r["latency_ms"] for r in rows if r.get("online") is True and r.get("latency_ms") is not None]
    avg_latency = f"{sum(valid_latencies) / len(valid_latencies):.1f} ms" if valid_latencies else "—"

    total_probes = sum(get_host_stats(t["host"])["total"] for t in st.session_state.targets)
    total_ok = sum(get_host_stats(t["host"])["success"] for t in st.session_state.targets)
    overall_uptime = f"{(total_ok / total_probes) * 100:.1f}%" if total_probes > 0 else "—"

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Monitored Hosts", total_hosts)
    k2.metric("Online", online_hosts, delta=f"{online_hosts}/{total_hosts} active" if total_hosts else None)
    k3.metric("Offline", offline_hosts, delta="0 issues" if offline_hosts == 0 else f"{offline_hosts} down", delta_color="inverse")
    k4.metric("Avg. Latency", avg_latency)
    k5.metric("Overall SLA Uptime", overall_uptime)

    st.markdown("")

    # Filter & Export Toolbar
    f_col1, f_col2, f_col3 = st.columns([3, 1.5, 1.2])
    with f_col1:
        search_q = st.text_input(
            "Search Hosts",
            placeholder="Filter by host name, IP, URL, or status...",
            label_visibility="collapsed",
        ).strip().lower()
    with f_col2:
        status_filter = st.selectbox(
            "Status Filter",
            options=["All Statuses", "ONLINE Only", "OFFLINE Only"],
            label_visibility="collapsed",
        )
    with f_col3:
        st.download_button(
            label="⬇ Export CSV Report",
            data=build_csv_report(rows),
            file_name=f"network_health_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            mime="text/csv",
            use_container_width=True,
        )

    filtered_rows = []
    for r in rows:
        if status_filter == "ONLINE Only" and not r.get("online"):
            continue
        if status_filter == "OFFLINE Only" and r.get("online"):
            continue
        if search_q:
            haystack = f"{r['name']} {r['host']} {r['status']} {r['detail']}".lower()
            if search_q not in haystack:
                continue
        filtered_rows.append(r)

    # Host Health Matrix Table
    st.subheader("📋 Host Health Matrix")
    table_records = [
        {
            "Host Name": r["name"],
            "Target (IP / URL)": r["host"],
            "Status": "🟢 ONLINE" if r.get("online") else "🔴 OFFLINE",
            "Probe Method": r.get("method", r.get("protocol", "AUTO")),
            "Latency (ms)": "—" if r.get("latency_ms") is None else f"{r['latency_ms']:.1f} ms",
            "Response Quality": latency_tier(r.get("latency_ms") if r.get("online") else None),
            "Uptime %": "—" if r.get("uptime_pct") is None else f"{r['uptime_pct']:.1f}%",
            "Checks": r.get("checks", 0),
            "Last Check": r.get("last_check", "—"),
            "Diagnostic Detail": r.get("detail", ""),
        }
        for r in filtered_rows
    ]
    st.dataframe(table_records, use_container_width=True, hide_index=True)

    # Latency Analytics & Comparison Tabs
    tab_trend, tab_compare = st.tabs(["📈 Live Latency Trend", "📊 Current Latency Comparison"])

    with tab_trend:
        if st.session_state.targets:
            host_map = {f"{t['name']} ({t['host']})": t["host"] for t in st.session_state.targets}
            selected_label = st.selectbox("Select host to inspect history:", options=list(host_map.keys()))
            selected_host = host_map[selected_label]
            st_rec = get_host_stats(selected_host)
            valid_samples = [v for v in st_rec["latencies"] if v is not None]

            if valid_samples:
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("Min Latency", f"{min(valid_samples):.1f} ms")
                m2.metric("Average Latency", f"{sum(valid_samples) / len(valid_samples):.1f} ms")
                m3.metric("Max Latency", f"{max(valid_samples):.1f} ms")
                m4.metric("Successful Probes", f"{st_rec['success']} / {st_rec['total']}")

                chart_rows = {
                    f"Sample #{i + 1}": val
                    for i, val in enumerate(st_rec["latencies"])
                    if val is not None
                }
                st.line_chart({"Latency (ms)": list(chart_rows.values())}, height=230)
            else:
                st.info("No successful latency samples recorded yet for this host.")

    with tab_compare:
        online_items = [r for r in rows if r.get("online") and r.get("latency_ms") is not None]
        if online_items:
            bar_data = {r["name"]: r["latency_ms"] for r in online_items}
            st.bar_chart(bar_data, height=240)
        else:
            st.info("Run a health check to compare live response latency across online targets.")

    # Auto-refresh loop when enabled
    if st.session_state.auto_run:
        time.sleep(refresh_sec)
        st.rerun()


if __name__ == "__main__":
    main()
