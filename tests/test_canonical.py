"""Tests for restricted portable canonical JSON."""

import unittest

from retrywitness.canonical import (
    MAX_JSON_BYTES,
    MAX_JSON_DEPTH,
    MAX_SAFE_INT,
    MIN_SAFE_INT,
    CanonicalJsonError,
    canonical_digest,
    canonicalize_value,
    parse_canonical_json,
)


class TestCanonicalJson(unittest.TestCase):
    def test_key_order_independent_digest(self) -> None:
        a = parse_canonical_json('{"b": 2, "a": 1, "nested": {"y": true, "x": null}}')
        b = parse_canonical_json('{"nested": {"x": null, "y": true}, "a": 1, "b": 2}')
        self.assertEqual(canonicalize_value(a), canonicalize_value(b))
        self.assertEqual(canonical_digest(a), canonical_digest(b))

    def test_unicode_preserved_without_normalization(self) -> None:
        nfc = "\u00e9"       # é
        nfd = "e\u0301"      # e + combining acute
        self.assertEqual(canonicalize_value(nfc), f'"{nfc}"')
        self.assertEqual(canonicalize_value(nfd), f'"{nfd}"')
        self.assertNotEqual(canonical_digest(nfc), canonical_digest(nfd))

    def test_supplementary_unicode_and_escaping(self) -> None:
        val = {"emoji": "\U0001f680", "quote": 'a"b\\c'}
        c = canonicalize_value(val)
        self.assertIn("\U0001f680", c)
        self.assertEqual(parse_canonical_json(c), val)

    def test_safe_integer_boundaries(self) -> None:
        self.assertEqual(canonicalize_value(MAX_SAFE_INT), str(MAX_SAFE_INT))
        self.assertEqual(canonicalize_value(MIN_SAFE_INT), str(MIN_SAFE_INT))
        with self.assertRaises(CanonicalJsonError):
            canonicalize_value(MAX_SAFE_INT + 1)
        with self.assertRaises(CanonicalJsonError):
            canonicalize_value(MIN_SAFE_INT - 1)

    def test_rejects_duplicate_keys(self) -> None:
        with self.assertRaises(CanonicalJsonError):
            parse_canonical_json('{"a": 1, "a": 2}')

    def test_rejects_floats_and_non_finite(self) -> None:
        for bad in ("1.5", "1e5", "NaN", "Infinity", "-Infinity", "-0"):
            with self.assertRaises(CanonicalJsonError, msg=f"Should reject {bad}"):
                parse_canonical_json(bad)
        with self.assertRaises(CanonicalJsonError):
            canonicalize_value(1.5)

    def test_rejects_invalid_surrogates(self) -> None:
        with self.assertRaises(CanonicalJsonError):
            canonicalize_value("\ud800")

    def test_enforces_byte_and_depth_limits(self) -> None:
        oversized = '"' + ("a" * (MAX_JSON_BYTES + 1)) + '"'
        with self.assertRaises(CanonicalJsonError):
            parse_canonical_json(oversized)

        deep: list = []
        cur = deep
        for _ in range(MAX_JSON_DEPTH + 2):
            nxt: list = []
            cur.append(nxt)
            cur = nxt
        with self.assertRaises(CanonicalJsonError):
            canonicalize_value(deep)

    def test_reusable_canonical_json_fixtures(self) -> None:
        import json
        from pathlib import Path

        fixture_path = Path(__file__).resolve().parent / "fixtures" / "canonical_json_fixtures.json"
        data = json.loads(fixture_path.read_text(encoding="utf-8"))
        for case in data["valid"]:
            parsed = parse_canonical_json(case["raw"])
            self.assertEqual(canonicalize_value(parsed), case["expected_canonical"], case["name"])
            self.assertEqual(canonical_digest(parsed), case["expected_digest"], case["name"])
        for case in data["invalid"]:
            with self.assertRaises(CanonicalJsonError, msg=case["name"]):
                parse_canonical_json(case["raw"])
