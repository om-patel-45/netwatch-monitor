# 🌐 Network Health Monitoring Dashboard

A full-stack Python **Network Health Monitoring Dashboard** built with **Streamlit** (for web & cloud deployment) and **Tkinter** (for local desktop execution), powered by a concurrent multi-protocol probing engine (**ICMP Ping + TCP Handshake + HTTPS Latency**).

---

## ✨ Key Features

- **Cloud-Compatible Multi-Protocol Engine (`AUTO` Mode):** Automatically uses ICMP `ping` when available and seamlessly falls back to **TCP Socket Handshakes** (ports `443` / `53` / `80`) or **HTTPS Requests** when deployed on cloud platforms (such as Streamlit Community Cloud) where raw ICMP packets are blocked by container firewalls.
- **Concurrent Worker Pool:** Uses `ThreadPoolExecutor` so all hosts are probed in parallel without slow targets delaying healthy ones.
- **Executive KPI Summary Cards:** Real-time metrics for **Monitored Hosts**, **Online**, **Offline**, **Average Latency (ms)**, and **Overall SLA Uptime %**.
- **Interactive Analytics & Charts:**
  - **Live Latency Trend:** Rolling response-time line chart with Min, Average, Max, and probe success ratio per host.
  - **Current Latency Comparison:** Side-by-side bar chart comparing response speeds across online targets.
- **Live Search, Status Filtering & CSV Reports:** Filter targets dynamically by name/IP/status and export timestamped diagnostic CSV reports.

---

## 📁 Repository Structure

```text
network-health-monitoring-dashboard/
├── streamlit_app.py          # Main Streamlit web dashboard (Cloud & Local entry point)
├── monitor_engine.py         # Shared concurrent probing engine (ICMP, TCP, HTTPS)
├── desktop_monitor.py        # Optional Tkinter desktop GUI application
├── test_monitor_engine.py    # Automated unit test suite
├── targets.json              # Default monitored endpoints
├── requirements.txt          # Python dependencies (streamlit)
├── .streamlit/config.toml    # Clean Streamlit UI theme configuration
├── .gitignore                # Git ignore rules
└── README.md                 # Setup, deployment & presentation documentation
```

---

## 🚀 How to Run & Deploy

### 1. Run Locally (Web Dashboard)
```bash
pip install -r requirements.txt
streamlit run streamlit_app.py
```

### 2. Deploy on Streamlit Community Cloud
1. Upload all files in this repository directly to the **root** of your GitHub repository (`main` branch).
2. Open [share.streamlit.io](https://share.streamlit.io) → **Create app**.
3. Select your repository, branch `main`, and set **Main file path** to:
   ```text
   streamlit_app.py
   ```
4. Click **Deploy**.

### 3. Run Unit Tests
```bash
python -m unittest test_monitor_engine.py
```
