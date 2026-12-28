from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.services.network_env import provider_network_env


class ProviderNetworkEnvTests(unittest.TestCase):
    def test_dead_local_proxy_is_removed_only_inside_context(self) -> None:
        env = {
            "PROVIDER_IGNORE_PROXY_ENV": "false",
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "ALL_PROXY": "http://127.0.0.1:9",
        }

        with patch.dict(os.environ, env, clear=False):
            with provider_network_env():
                self.assertNotIn("HTTP_PROXY", os.environ)
                self.assertNotIn("HTTPS_PROXY", os.environ)
                self.assertNotIn("ALL_PROXY", os.environ)

            self.assertEqual(os.environ["HTTP_PROXY"], "http://127.0.0.1:9")
            self.assertEqual(os.environ["HTTPS_PROXY"], "http://127.0.0.1:9")
            self.assertEqual(os.environ["ALL_PROXY"], "http://127.0.0.1:9")

    def test_regular_proxy_is_kept_by_default(self) -> None:
        env = {
            "PROVIDER_IGNORE_PROXY_ENV": "false",
            "HTTP_PROXY": "http://proxy.example:8080",
        }
        with patch.dict(os.environ, env, clear=False):
            with provider_network_env():
                self.assertEqual(os.environ["HTTP_PROXY"], "http://proxy.example:8080")

    def test_all_proxies_can_be_ignored_explicitly(self) -> None:
        env = {
            "PROVIDER_IGNORE_PROXY_ENV": "true",
            "HTTP_PROXY": "http://proxy.example:8080",
        }

        with patch.dict(os.environ, env, clear=False):
            with provider_network_env():
                self.assertNotIn("HTTP_PROXY", os.environ)

            self.assertEqual(os.environ["HTTP_PROXY"], "http://proxy.example:8080")


if __name__ == "__main__":
    unittest.main()
