"""
monitor_engine.py
=================
Core multi-protocol network health probing engine.
Supports ICMP Ping (local/LAN), TCP Socket Handshake (port 443/53/80),
and HTTP/HTTPS GET/HEAD latency checks so the dashboard works seamlessly
both on local desktops and on cloud platforms (like Streamlit Community Cloud)
where raw ICMP packets are blocked by firewalls.
"""

from __future__ import annotations

import platform
import re
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any

LATENCY_PATTERN = re.compile(r"time[=<]\s*([\d.]+)\s*ms", re.IGNORECASE)
HOST_VALIDATION_PATTERN = re.compile(r"^[a-zA-Z0-9._-]+$")

DEFAULT_TARGETS: list[dict[str, Any]] = [
    {"name": "Google DNS", "host": "8.8.8.8", "protocol": "AUTO", "port": 53},
    {"name": "Cloudflare DNS", "host": "1.1.1.1", "protocol": "AUTO", "port": 443},
    {"name": "Google Web", "host": "https://www.google.com", "protocol": "HTTPS", "port": 443},
    {"name": "GitHub API", "host": "https://api.github.com", "protocol": "HTTPS", "port": 443},
    {"name": "Cloudflare Edge", "host": "https://www.cloudflare.com", "protocol": "HTTPS", "port": 443},
]


def normalize_target_input(raw_host: str, protocol: str = "AUTO", port: int = 443) -> tuple[str, str, int]:
    """Normalize user input into (clean_target, resolved_protocol, resolved_port)."""
    target = raw_host.strip()
    proto = protocol.upper().strip()

    if target.startswith("https://"):
        return target, "HTTPS", 443
    if target.startswith("http://"):
        return target, "HTTP", 80

    if proto in ("HTTP", "HTTPS"):
        scheme = proto.lower()
        return f"{scheme}://{target}", proto, (443 if proto == "HTTPS" else 80)

    return target, proto, int(port)


def is_valid_host_input(host: str) -> bool:
    """Validate URL, IPv4, IPv6, or domain hostname safely against malformed flags."""
    target = host.strip()
    if not target or len(target) > 255 or target.startswith("-"):
        return False

    if target.startswith(("http://", "https://")):
        parsed = urllib.parse.urlparse(target)
        hostname = parsed.hostname or ""
        if not hostname:
            return False
        target = hostname

    if ":" in target:
        try:
            socket.inet_pton(socket.AF_INET6, target)
            return True
        except OSError:
            return False

    return bool(HOST_VALIDATION_PATTERN.match(target))


def probe_icmp(host: str, timeout: int = 2) -> tuple[bool, float | None, str]:
    """Probe a host using OS-native ICMP ping."""
    clean_host = urllib.parse.urlparse(host).hostname or host
    if not is_valid_host_input(clean_host):
        return False, None, "Invalid host format"

    system = platform.system().lower()
    if system == "windows":
        command = ["ping", "-n", "1", "-w", str(timeout * 1000), clean_host]
    elif system == "darwin":
        command = ["ping", "-c", "1", "-W", str(timeout * 1000), clean_host]
    else:
        command = ["ping", "-c", "1", "-W", str(timeout), clean_host]

    started = time.perf_counter()
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if system == "windows" else 0
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout + 2,
            creationflags=creationflags,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        output = f"{result.stdout or ''}\n{result.stderr or ''}"
        online = result.returncode == 0

        match = LATENCY_PATTERN.search(output)
        if match:
            latency: float | None = round(float(match.group(1)), 1)
        elif online:
            latency = round(elapsed_ms, 1)
        else:
            latency = None

        if online:
            return True, latency, "ICMP Echo Reply received"

        lower_out = output.lower()
        if "could not find host" in lower_out or "name or service not known" in lower_out or "unknown host" in lower_out:
            return False, None, "DNS resolution failed"
        if "unreachable" in lower_out:
            return False, None, "Destination host unreachable"
        if "timed out" in lower_out or "100% packet loss" in lower_out or "100.0% packet loss" in lower_out:
            return False, None, "ICMP timed out / blocked by firewall"
        return False, None, "No ICMP response"

    except FileNotFoundError:
        return False, None, "ICMP ping binary unavailable in container"
    except subprocess.TimeoutExpired:
        return False, None, "ICMP process timed out"
    except Exception as exc:
        return False, None, f"ICMP error: {exc}"


def probe_tcp(host: str, port: int = 443, timeout: float = 2.5) -> tuple[bool, float | None, str]:
    """Measure TCP 3-way handshake latency to host:port (works in cloud containers)."""
    clean_host = urllib.parse.urlparse(host).hostname or host
    if not is_valid_host_input(clean_host):
        return False, None, "Invalid host format"

    started = time.perf_counter()
    try:
        with socket.create_connection((clean_host, int(port)), timeout=timeout):
            latency = round((time.perf_counter() - started) * 1000.0, 1)
            return True, latency, f"TCP port {port} connected"
    except socket.gaierror:
        return False, None, "DNS resolution failed"
    except socket.timeout:
        return False, None, f"TCP port {port} timed out"
    except ConnectionRefusedError:
        return False, None, f"TCP port {port} connection refused"
    except OSError as exc:
        return False, None, f"Network unreachable ({exc.strerror or exc})"


def probe_http(target: str, timeout: float = 3.5) -> tuple[bool, float | None, str]:
    """Measure HTTP/HTTPS round-trip response latency."""
    url = target if target.startswith(("http://", "https://")) else f"https://{target}"
    if not is_valid_host_input(url):
        return False, None, "Invalid URL format"

    req = urllib.request.Request(
        url,
        method="GET",
        headers={"User-Agent": "NetworkHealthMonitor/2.1"},
    )
    ctx = ssl.create_default_context()
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            latency = round((time.perf_counter() - started) * 1000.0, 1)
            code = getattr(resp, "status", 200)
            return True, latency, f"HTTP {code} OK"
    except urllib.error.HTTPError as http_err:
        # An HTTP status like 401/403/405 still confirms the server is live and responding
        latency = round((time.perf_counter() - started) * 1000.0, 1)
        if http_err.code < 500:
            return True, latency, f"HTTP {http_err.code} (Server Reachable)"
        return False, latency, f"HTTP {http_err.code} Server Error"
    except urllib.error.URLError as url_err:
        return False, None, f"Connection failed: {url_err.reason}"
    except Exception as exc:
        return False, None, f"HTTP probe error: {exc}"


def check_host(
    host: str,
    timeout: int = 2,
    protocol: str = "AUTO",
    port: int = 443,
) -> tuple[bool, float | None, str, str]:
    """
    Unified smart probe returning (is_online, latency_ms, detail, method_used).
    - HTTP / HTTPS: Direct web latency probe.
    - TCP: Direct TCP socket handshake on specified port.
    - ICMP: OS ping only.
    - AUTO: Tries ICMP ping first; if blocked/unavailable (e.g., Streamlit Cloud),
            automatically falls back to TCP handshake (port 443/53/80) so public
            hosts still report accurate latency!
    """
    proto = protocol.upper().strip()

    if proto in ("HTTP", "HTTPS") or host.startswith(("http://", "https://")):
        ok, lat, detail = probe_http(host, timeout=max(float(timeout), 3.0))
        return ok, lat, detail, "HTTPS" if "https" in host.lower() or proto == "HTTPS" else "HTTP"

    if proto == "TCP":
        ok, lat, detail = probe_tcp(host, port=port, timeout=float(timeout))
        return ok, lat, detail, f"TCP:{port}"

    if proto == "ICMP":
        ok, lat, detail = probe_icmp(host, timeout=timeout)
        return ok, lat, detail, "ICMP"

    # AUTO mode: ICMP first, then smart TCP fallback
    ok, lat, detail = probe_icmp(host, timeout=timeout)
    if ok:
        return True, lat, detail, "ICMP"

    # Fallback to TCP handshake (try configured port, then 443/80 if different)
    ports_to_try = [int(port)]
    for fallback_p in (443, 80, 53):
        if fallback_p not in ports_to_try:
            ports_to_try.append(fallback_p)

    for p in ports_to_try[:2]:
        tcp_ok, tcp_lat, tcp_detail = probe_tcp(host, port=p, timeout=float(timeout))
        if tcp_ok:
            return True, tcp_lat, f"{tcp_detail} (ICMP blocked)", f"TCP:{p}"

    return False, None, detail, "AUTO"


def run_concurrent_sweep(
    targets: list[dict[str, Any]],
    timeout: int = 2,
) -> list[dict[str, Any]]:
    """Probe all targets concurrently and return ordered result dictionaries."""
    if not targets:
        return []

    max_workers = min(16, len(targets))
    results_by_key: dict[str, dict[str, Any]] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {}
        for idx, t in enumerate(targets):
            fut = executor.submit(
                check_host,
                t["host"],
                timeout,
                t.get("protocol", "AUTO"),
                int(t.get("port", 443)),
            )
            future_map[fut] = (idx, t)

        for future in as_completed(future_map):
            idx, target = future_map[future]
            checked_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            try:
                online, latency, detail, method = future.result()
            except Exception as exc:
                online, latency, detail, method = False, None, str(exc), target.get("protocol", "AUTO")

            results_by_key[f"{idx}:{target['host']}"] = {
                "name": target["name"],
                "host": target["host"],
                "protocol": target.get("protocol", "AUTO"),
                "port": int(target.get("port", 443)),
                "method": method,
                "online": online,
                "status": "ONLINE" if online else "OFFLINE",
                "latency_ms": latency,
                "last_check": checked_at,
                "detail": detail,
            }

    return [results_by_key[f"{idx}:{t['host']}"] for idx, t in enumerate(targets)]
