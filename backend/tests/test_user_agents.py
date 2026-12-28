"""Browser e sistema delle sessioni, dallo user agent."""

from __future__ import annotations

import unittest

from app.services.user_agents import describe_user_agent


class DescribeUserAgentTests(unittest.TestCase):
    def test_common_browsers(self) -> None:
        cases = {
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0": "Firefox su Windows",
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1": "Safari su iPhone",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36": "Chrome su macOS",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0": "Edge su Windows",
            "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/26.0 Chrome/122.0.0.0 Mobile Safari/537.36": "Samsung Internet su Android",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/130.0.0.0 Safari/537.36": "Chrome su Linux",
            "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/130.0 Mobile/15E148 Safari/604.1": "Chrome su iPad",
        }
        for agent, expected in cases.items():
            with self.subTest(expected=expected):
                self.assertEqual(describe_user_agent(agent), expected)

    def test_unknown_or_missing(self) -> None:
        self.assertIsNone(describe_user_agent(None))
        self.assertIsNone(describe_user_agent(""))
        self.assertIsNone(describe_user_agent("python-requests/2.32"))
        self.assertEqual(describe_user_agent("curl/8.0 (Linux)"), "Browser su Linux")


if __name__ == "__main__":
    unittest.main()
