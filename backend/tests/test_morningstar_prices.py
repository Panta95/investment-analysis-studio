import json
from datetime import date
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

import requests

from app.services.morningstar_prices import CHART_URL, chart_token, fetch_nav, status
from app.services.provider_contract import ProviderFailure


def response(code=200):
    result = requests.Response()
    result.status_code = code
    result._content = b'[{"series":[{"date":"2026-01-05","nav":100}]}]'
    return result


class MorningstarPricesTests(TestCase):
    def session(self, codes):
        replies = iter(response(c) for c in codes)
        session = SimpleNamespace(
            html='const x={token:variable}; const data={maasToken:"safe-test-token-not-a-credential"}',
            _init_browser_session=Mock(),
        )

        def get(url, **kwargs):
            if url == CHART_URL:
                page = response()
                page._content = session.html.encode()
                return page
            return next(replies)

        session.get = Mock(side_effect=get)
        return session

    def fetch(self, session):
        return fetch_nav(session, "TEST", date(2026, 1, 1), date(2026, 1, 6))

    def test_401_renews_token_once_then_returns_real_series(self):
        session = self.session([401, 200])
        self.assertEqual(self.fetch(session)[0]["nav"], 100)
        self.assertEqual(
            sum(call.args[0] == CHART_URL for call in session.get.call_args_list), 2
        )
        session._init_browser_session.assert_called_once()
        self.assertEqual(session.get.call_args.kwargs["timeout"], (15, 90))

    def test_persistent_auth_and_rate_limit_are_not_retried_forever(self):
        for codes, expected, retries in [
            ([401, 401], "authentication", 1),
            ([403], "authentication", 0),
            ([429], "rate_limit", 0),
        ]:
            session = self.session(codes)
            with self.assertRaises(ProviderFailure) as error:
                self.fetch(session)
            self.assertEqual(error.exception.error_code, expected)
            self.assertEqual(session._init_browser_session.call_count, retries)
            self.assertNotIn("safe-test-token", str(error.exception))

    def test_missing_token_and_transport_timeout(self):
        session = self.session([])
        session.html = "const data={token:variable};"
        with self.assertRaises(ProviderFailure) as error:
            self.fetch(session)
        self.assertEqual(error.exception.error_code, "authentication")
        self.assertTrue(
            all(call.args[0] == CHART_URL for call in session.get.call_args_list)
        )
        self.assertEqual(status()["stage"], "token")
        session = self.session([])
        session.get.side_effect = requests.Timeout("token=secret")
        with self.assertRaises(ProviderFailure) as error:
            self.fetch(session)
        self.assertEqual(error.exception.error_code, "timeout")
        self.assertNotIn("secret", str(error.exception))

    def test_token_property_is_not_confused_with_javascript_variable(self):
        self.assertEqual(
            chart_token(self.session([])), "safe-test-token-not-a-credential"
        )
        session = self.session([])
        session.html = (
            'token:"first-secret-token-value",token:"second-secret-token-value"'
        )
        self.assertIsNone(chart_token(session))

    def nuxt_page(self, data):
        return (
            "<script>const x={token:variable}</script>"
            '<script type="application/json" data-nuxt-data="nuxt-app" '
            f'id="__NUXT_DATA__">{json.dumps(data)}</script>'
        )

    def test_token_reference_in_nuxt_payload_is_resolved(self):
        # Pagina di novembre 2026: "maasToken":3 indica la posizione nell'array.
        session = self.session([200])
        session.html = self.nuxt_page(
            [
                ["ShallowReactive", 1],
                {"page": 2, "maasToken": 3},
                "chart",
                "a.b-c_d" * 4,
            ]
        )
        self.assertEqual(chart_token(session), "a.b-c_d" * 4)
        self.assertEqual(self.fetch(session)[0]["nav"], 100)
        session._init_browser_session.assert_not_called()

    def test_invalid_or_ambiguous_nuxt_references_give_no_token(self):
        good = "safe-test-token-not-a-credential"
        for data in [
            [{"maasToken": 9}, good],
            [{"maasToken": True}, good],
            [{"maasToken": 1}, "<html>no token here</html>"],
            [{"maasToken": 2}, {"maasToken": 3}, good, "other-safe-test-token-value"],
            {"page": [good]},
        ]:
            with self.subTest(data=data):
                session = self.session([])
                session.html = self.nuxt_page(data)
                self.assertIsNone(chart_token(session))
        session = self.session([])
        session.html = '<script id="__NUXT_DATA__">[{"maasToken":1},</script>'
        self.assertIsNone(chart_token(session))
