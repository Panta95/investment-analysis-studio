"""Existing preview tokens must survive service extraction unchanged."""

import unittest

from app.services.imports.fingerprint import digest


class ImportFingerprintTests(unittest.TestCase):
    def test_persisted_unicode_and_number_representation(self):
        expected = "f01a4fe5c51c03068e5d0b55424803592ea2a8a2672ccc1b38526005842a0ba4"
        self.assertEqual(digest({"è": ["document", 1.5], "version": 2}), expected)
        self.assertEqual(digest({"version": 2, "è": ["document", 1.5]}), expected)

    def test_non_finite_values_remain_invalid(self):
        with self.assertRaises(ValueError):
            digest({"value": float("nan")})
