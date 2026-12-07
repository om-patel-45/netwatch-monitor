"""
Unit Tests for Network Health Monitoring Dashboard
Run with: python -m unittest test_monitor_engine.py
"""

import unittest
from unittest.mock import MagicMock, patch
import monitor_engine as me


class TestMonitorEngine(unittest.TestCase):
    def test_valid_hosts_and_urls(self):
        self.assertTrue(me.is_valid_host_input("8.8.8.8"))
        self.assertTrue(me.is_valid_host_input("https://www.google.com"))
        self.assertTrue(me.is_valid_host_input("api.github.com"))
        self.assertTrue(me.is_valid_host_input("::1"))

    def test_invalid_or_unsafe_inputs(self):
        self.assertFalse(me.is_valid_host_input(""))
        self.assertFalse(me.is_valid_host_input("-c 10 8.8.8.8"))
        self.assertFalse(me.is_valid_host_input("8.8.8.8; rm -rf /"))

    def test_normalize_target_input(self):
        self.assertEqual(me.normalize_target_input("https://google.com", "AUTO", 443), ("https://google.com", "HTTPS", 443))
        self.assertEqual(me.normalize_target_input("example.com", "HTTP", 443), ("http://example.com", "HTTP", 80))
        self.assertEqual(me.normalize_target_input("8.8.8.8", "AUTO", 53), ("8.8.8.8", "AUTO", 53))

    @patch("monitor_engine.probe_tcp")
    @patch("monitor_engine.probe_icmp")
    def test_auto_mode_falls_back_to_tcp_when_icmp_blocked(self, mock_icmp, mock_tcp):
        mock_icmp.return_value = (False, None, "ICMP ping binary unavailable in container")
        mock_tcp.return_value = (True, 12.4, "TCP port 443 connected")

        online, latency, detail, method = me.check_host("1.1.1.1", protocol="AUTO", port=443)
        self.assertTrue(online)
        self.assertEqual(latency, 12.4)
        self.assertEqual(method, "TCP:443")
        self.assertIn("ICMP blocked", detail)


if __name__ == "__main__":
    unittest.main()
