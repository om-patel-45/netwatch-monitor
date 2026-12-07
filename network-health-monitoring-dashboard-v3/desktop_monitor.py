"""
desktop_monitor.py
==================
Optional local desktop GUI (Tkinter) powered by the shared monitor_engine.py.
Run locally with: python desktop_monitor.py
"""

from __future__ import annotations

import csv
import json
import platform
import queue
import threading
import time
import tkinter as tk
from collections import deque
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from monitor_engine import (
    DEFAULT_TARGETS,
    is_valid_host_input,
    normalize_target_input,
    run_concurrent_sweep,
)

APP_DIR = Path(__file__).resolve().parent
CONFIG_FILE = APP_DIR / "targets.json"
LOG_FILE = APP_DIR / "monitor_log.csv"


def load_targets() -> list[dict[str, Any]]:
    if not CONFIG_FILE.exists():
        save_targets(DEFAULT_TARGETS)
        return [t.copy() for t in DEFAULT_TARGETS]
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) and raw else [t.copy() for t in DEFAULT_TARGETS]
    except (OSError, json.JSONDecodeError):
        return [t.copy() for t in DEFAULT_TARGETS]


def save_targets(targets: list[dict[str, Any]]) -> None:
    try:
        CONFIG_FILE.write_text(json.dumps(targets, indent=2), encoding="utf-8")
    except OSError:
        pass


class DesktopMonitorApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Network Health Monitoring Dashboard (Desktop)")
        self.root.geometry("1080x680")
        self.root.minsize(880, 560)
        self.root.configure(bg="#F1F5F9")

        self.targets = load_targets()
        self.results: dict[str, dict[str, Any]] = {}
        self.stats: dict[str, dict[str, Any]] = {
            t["host"]: {"total": 0, "success": 0, "latencies": deque(maxlen=25)} for t in self.targets
        }
        self.running = False
        self.stop_event = threading.Event()
        self.events: queue.Queue[list[dict[str, Any]]] = queue.Queue()
        self.interval = tk.IntVar(value=5)
        self.status_var = tk.StringVar(value="Ready — Click 'Start Monitoring' or 'Check Now'")

        self._build_ui()
        self._refresh_table()
        self.root.after(200, self._poll_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Treeview", font=("Segoe UI", 10), rowheight=32)
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"), background="#E2E8F0")

        header = tk.Frame(self.root, bg="#0F172A", padx=22, pady=16)
        header.pack(fill="x")
        tk.Label(header, text="NETWORK HEALTH MONITORING DASHBOARD", bg="#0F172A", fg="white", font=("Segoe UI", 17, "bold")).pack(anchor="w")
        tk.Label(header, text="Concurrent multi-protocol (ICMP / TCP / HTTPS) availability & latency monitor", bg="#0F172A", fg="#94A3B8", font=("Segoe UI", 10)).pack(anchor="w")

        controls = tk.Frame(self.root, bg="#F1F5F9", padx=22, pady=12)
        controls.pack(fill="x")
        self.start_btn = tk.Button(controls, text="▶ Start Monitoring", command=self.start, bg="#059669", fg="white", relief="flat", padx=14, pady=7, font=("Segoe UI", 10, "bold"), cursor="hand2")
        self.start_btn.pack(side="left")
        self.stop_btn = tk.Button(controls, text="■ Stop", command=self.stop, bg="#CBD5E1", fg="#0F172A", relief="flat", padx=14, pady=7, font=("Segoe UI", 10, "bold"), state="disabled", cursor="hand2")
        self.stop_btn.pack(side="left", padx=8)
        tk.Button(controls, text="↻ Check Now", command=self.check_now, bg="#2563EB", fg="white", relief="flat", padx=12, pady=7, font=("Segoe UI", 10, "bold"), cursor="hand2").pack(side="left", padx=(0, 16))

        tk.Label(controls, text="Interval (sec):", bg="#F1F5F9", fg="#475569").pack(side="left")
        ttk.Combobox(controls, textvariable=self.interval, values=[3, 5, 10, 15, 30], width=4, state="readonly").pack(side="left", padx=6)

        tk.Button(controls, text="+ Add Host", command=self.add_host, bg="white", fg="#0F172A", relief="solid", bd=1, padx=12, pady=6, cursor="hand2").pack(side="right")
        tk.Button(controls, text="Remove Selected", command=self.remove_host, bg="white", fg="#DC2626", relief="solid", bd=1, padx=12, pady=6, cursor="hand2").pack(side="right", padx=8)

        panel = tk.Frame(self.root, bg="white", padx=14, pady=12, highlightbackground="#CBD5E1", highlightthickness=1)
        panel.pack(fill="both", expand=True, padx=22, pady=(0, 12))

        top_bar = tk.Frame(panel, bg="white")
        top_bar.pack(fill="x", pady=(0, 8))
        tk.Label(top_bar, text="HOST HEALTH MATRIX", bg="white", fg="#0F172A", font=("Segoe UI", 11, "bold")).pack(side="left")
        tk.Button(top_bar, text="Export CSV", command=self.export_csv, bg="#EFF6FF", fg="#2563EB", relief="flat", padx=10, pady=5, cursor="hand2").pack(side="right")

        cols = ("name", "host", "method", "status", "latency", "uptime", "last_check", "detail")
        self.table = ttk.Treeview(panel, columns=cols, show="headings", selectmode="browse")
        headers = {"name": "HOST NAME", "host": "TARGET", "method": "METHOD", "status": "STATUS", "latency": "LATENCY", "uptime": "UPTIME %", "last_check": "LAST CHECK", "detail": "DIAGNOSTIC DETAIL"}
        widths = {"name": 140, "host": 165, "method": 80, "status": 90, "latency": 85, "uptime": 80, "last_check": 140, "detail": 230}
        for c in cols:
            self.table.heading(c, text=headers[c])
            self.table.column(c, width=widths[c], anchor="w" if c in ("name", "host", "detail") else "center")
        self.table.pack(fill="both", expand=True)
        self.table.tag_configure("online", foreground="#059669")
        self.table.tag_configure("offline", foreground="#DC2626")

        footer = tk.Frame(self.root, bg="#E2E8F0", padx=22, pady=8)
        footer.pack(fill="x", side="bottom")
        tk.Label(footer, textvariable=self.status_var, bg="#E2E8F0", fg="#475569", font=("Segoe UI", 9)).pack(side="left")
        tk.Label(footer, text=f"Python {platform.python_version()} • Multi-Protocol Engine", bg="#E2E8F0", fg="#64748B", font=("Segoe UI", 9)).pack(side="right")

    def _refresh_table(self) -> None:
        for item in self.table.get_children():
            self.table.delete(item)
        for t in self.targets:
            h = t["host"]
            st = self.stats.setdefault(h, {"total": 0, "success": 0, "latencies": deque(maxlen=25)})
            uptime = f"{(st['success'] / st['total']) * 100:.1f}%" if st["total"] > 0 else "—"
            r = self.results.get(h)
            if r:
                status = r["status"]
                lat = f"{r['latency_ms']:.1f} ms" if r["latency_ms"] is not None else "—"
                method = r.get("method", t.get("protocol", "AUTO"))
                checked = r["last_check"]
                detail = r["detail"]
                tag = "online" if r["online"] else "offline"
            else:
                status, lat, method, checked, detail, tag = "WAITING", "—", t.get("protocol", "AUTO"), "—", "Pending check", ""
            self.table.insert("", "end", iid=h, values=(t["name"], h, method, status, lat, uptime, checked, detail), tags=(tag,))

    def start(self) -> None:
        if self.running or not self.targets:
            return
        self.running = True
        self.stop_event.clear()
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.status_var.set("Live monitoring running...")
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self) -> None:
        self.running = False
        self.stop_event.set()
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.status_var.set("Monitoring stopped")

    def check_now(self) -> None:
        self.status_var.set("Running immediate sweep...")
        threading.Thread(target=self._single_sweep, daemon=True).start()

    def _single_sweep(self) -> None:
        rows = run_concurrent_sweep(list(self.targets), timeout=2)
        self.events.put(rows)
        self._append_log(rows)

    def _loop(self) -> None:
        while self.running and not self.stop_event.is_set():
            t0 = time.monotonic()
            self._single_sweep()
            wait_s = max(0.0, int(self.interval.get()) - (time.monotonic() - t0))
            if self.stop_event.wait(timeout=wait_s):
                break

    def _append_log(self, rows: list[dict[str, Any]]) -> None:
        new_file = not LOG_FILE.exists()
        try:
            with LOG_FILE.open("a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new_file:
                    w.writerow(["timestamp", "name", "host", "method", "status", "latency_ms", "detail"])
                for r in rows:
                    w.writerow([r["last_check"], r["name"], r["host"], r["method"], r["status"], r["latency_ms"] or "", r["detail"]])
        except OSError:
            pass

    def _poll_queue(self) -> None:
        updated = False
        while True:
            try:
                rows = self.events.get_nowait()
            except queue.Empty:
                break
            for r in rows:
                h = r["host"]
                self.results[h] = r
                st = self.stats.setdefault(h, {"total": 0, "success": 0, "latencies": deque(maxlen=25)})
                st["total"] += 1
                if r["online"]:
                    st["success"] += 1
                    st["latencies"].append(r["latency_ms"])
                else:
                    st["latencies"].append(None)
            updated = True
        if updated:
            self._refresh_table()
            self.status_var.set(f"Last update: {datetime.now().strftime('%H:%M:%S')}")
        self.root.after(200, self._poll_queue)

    def add_host(self) -> None:
        win = tk.Toplevel(self.root)
        win.title("Add Host")
        win.resizable(False, False)
        frm = tk.Frame(win, padx=18, pady=14)
        frm.pack()
        tk.Label(frm, text="Name:").grid(row=0, column=0, sticky="w", pady=4)
        e_name = tk.Entry(frm, width=28)
        e_name.grid(row=0, column=1, pady=4)
        tk.Label(frm, text="Host / URL:").grid(row=1, column=0, sticky="w", pady=4)
        e_host = tk.Entry(frm, width=28)
        e_host.grid(row=1, column=1, pady=4)

        def save() -> None:
            n, h = e_name.get().strip(), e_host.get().strip()
            if not n or not h or not is_valid_host_input(h):
                messagebox.showwarning("Invalid Input", "Enter a valid name and IP/domain/URL.", parent=win)
                return
            nh, np, nport = normalize_target_input(h, "AUTO", 443)
            if any(t["host"].lower() == nh.lower() for t in self.targets):
                messagebox.showwarning("Duplicate", "Host already exists.", parent=win)
                return
            self.targets.append({"name": n, "host": nh, "protocol": np, "port": nport})
            save_targets(self.targets)
            self._refresh_table()
            win.destroy()

        tk.Button(frm, text="Save", command=save, bg="#059669", fg="white", relief="flat", padx=12, pady=5).grid(row=2, column=1, sticky="e", pady=(10, 0))

    def remove_host(self) -> None:
        sel = self.table.selection()
        if not sel:
            return
        host = sel[0]
        self.targets = [t for t in self.targets if t["host"] != host]
        self.results.pop(host, None)
        save_targets(self.targets)
        self._refresh_table()

    def export_csv(self) -> None:
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")], initialfile="network_health_report.csv")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["name", "host", "method", "status", "latency_ms", "last_check", "detail"])
            for t in self.targets:
                r = self.results.get(t["host"])
                if r:
                    w.writerow([t["name"], t["host"], r["method"], r["status"], r["latency_ms"] or "", r["last_check"], r["detail"]])
        messagebox.showinfo("Exported", f"Saved to {path}")

    def _on_close(self) -> None:
        self.running = False
        self.stop_event.set()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    DesktopMonitorApp(root)
    root.mainloop()
