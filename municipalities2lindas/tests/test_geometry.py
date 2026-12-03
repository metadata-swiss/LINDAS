import unittest
from unittest.mock import MagicMock

import requests

from municipalities2lindas.src.geometry import (
    GeometryYearError,
    ProbeError,
    probe_newest_year,
    resolve_geometry_years,
)
from municipalities2lindas.src.lindas import GeometryLookupError
from municipalities2lindas.tests.helpers import make_test_config

UA = "test-agent"
BASE = "https://geo.ld.admin.ch/boundaries/canton/geometry-g1/2:{}"


def make_session(statuses):
    session = MagicMock()
    session.head.side_effect = lambda url, **kw: MagicMock(
        status_code=statuses.get(int(url.rsplit(":", 1)[1]), 404)
    )
    return session


def probe(session, start, floor):
    return probe_newest_year(
        "canton", "2", start, floor, session=session, verify=True, user_agent=UA
    )


class ProbeNewestYearTests(unittest.TestCase):
    def test_returns_newest_200(self):
        session = make_session({2026: 200, 2025: 200})
        self.assertEqual(probe(session, 2027, 2023), 2026)
        calls = session.head.call_args_list
        self.assertEqual(len(calls), 2)
        for call, year in zip(calls, (2027, 2026)):
            self.assertEqual(call.args, (BASE.format(year),))
            self.assertEqual(
                call.kwargs,
                {
                    "headers": {"User-Agent": UA},
                    "timeout": 10.0,
                    "verify": True,
                    "allow_redirects": True,
                },
            )

    def test_none_when_all_404(self):
        session = make_session({})
        self.assertIsNone(probe(session, 2026, 2024))
        self.assertEqual(session.head.call_count, 3)

    def test_floor_above_start_makes_no_request(self):
        session = make_session({})
        self.assertIsNone(probe(session, 2026, 2027))
        session.head.assert_not_called()

    def test_unexpected_status_raises(self):
        session = make_session({2027: 404, 2026: 503})
        with self.assertRaises(ProbeError):
            probe(session, 2027, 2023)

    def test_network_error_raises(self):
        session = MagicMock()
        session.head.side_effect = requests.ConnectTimeout
        with self.assertRaises(ProbeError):
            probe(session, 2027, 2023)


CANTON_IRI = "https://ld.admin.ch/canton/2"
MUNI_IRI = "https://ld.admin.ch/municipality/351"


class FakeClient:
    def __init__(self, live, session):
        self.live = live
        self.session = session

    def fetch_geometry_year(self, subject_iri):
        value = self.live.get(subject_iri)
        if isinstance(value, Exception):
            raise value
        return value


def head_session(published):
    """published: {(kind, year): status}; anything else 404."""

    session = MagicMock()

    def head(url, **kw):
        kind = url.split("/boundaries/")[1].split("/")[0]
        year = int(url.rsplit(":", 1)[1])
        return MagicMock(status_code=published.get((kind, year), 404))

    session.head.side_effect = head
    return session


def resolve(live, published, **config_overrides):
    session = head_session(published)
    client = FakeClient(live, session)
    config = make_test_config(**config_overrides)
    return resolve_geometry_years(config, 2027, client=client), session


class ResolveGeometryYearsTests(unittest.TestCase):
    def test_malformed_configured_year_raises_before_any_request(self):
        for overrides, name in (
            ({"canton_geometry_year": "2023a"}, "CANTON_GEOMETRY_YEAR"),
            ({"municipality_geometry_year": ""}, "MUNICIPALITY_GEOMETRY_YEAR"),
        ):
            with self.subTest(name=name):
                session = head_session({})
                client = FakeClient({}, session)
                client.fetch_geometry_year = MagicMock(return_value=None)
                config = make_test_config(**overrides)
                with self.assertRaisesRegex(ValueError, name):
                    resolve_geometry_years(config, 2027, client=client)
                client.fetch_geometry_year.assert_not_called()
                session.head.assert_not_called()

    def test_probe_wins(self):
        result, _ = resolve(
            {CANTON_IRI: 2023, MUNI_IRI: 2026},
            {("canton", 2026): 200, ("municipality", 2026): 200},
        )
        self.assertEqual(result.canton, "2026")
        self.assertEqual(result.municipality, "2026")
        self.assertEqual(result.details["canton"]["source"], "probe")
        self.assertEqual(result.details["municipality"]["source"], "probe")
        self.assertEqual(result.details["canton"]["configured"], "2023")
        self.assertEqual(result.details["canton"]["live"], "2023")

    def test_probe_older_than_live_keeps_live(self):
        result, _ = resolve(
            {CANTON_IRI: 2026, MUNI_IRI: 2026}, {("canton", 2025): 200}
        )
        self.assertEqual(result.canton, "2026")
        self.assertEqual(result.details["canton"]["source"], "live")

    def test_probe_error_falls_back_to_live(self):
        result, _ = resolve(
            {CANTON_IRI: 2026, MUNI_IRI: 2026}, {("canton", 2026): 503}
        )
        self.assertEqual(result.canton, "2026")
        self.assertEqual(result.details["canton"]["source"], "live")
        self.assertTrue(any(l.startswith("::warning::canton") for l in result.log))

    def test_probe_error_and_empty_live_uses_configured(self):
        result, _ = resolve({}, {("canton", 2027): 503})
        self.assertEqual(result.canton, "2023")
        self.assertEqual(result.details["canton"]["source"], "configured")
        self.assertIsNone(result.details["canton"]["live"])
        self.assertTrue(any(l.startswith("::warning::canton") for l in result.log))

    def test_live_lookup_error_still_probes(self):
        error = requests.ConnectionError("down")
        result, _ = resolve(
            {CANTON_IRI: error, MUNI_IRI: 2026}, {("canton", 2026): 200}
        )
        self.assertEqual(result.canton, "2026")
        self.assertEqual(result.details["canton"]["source"], "probe")
        self.assertTrue(
            any("::warning::canton" in line and "live" in line for line in result.log)
        )

    def test_live_lookup_and_probe_failure_raises(self):
        for error in (requests.ConnectionError("down"), GeometryLookupError("bad body")):
            for published in ({("canton", 2027): 503}, {}):
                with self.subTest(error=error, published=published):
                    with self.assertRaisesRegex(GeometryYearError, "canton"):
                        resolve({CANTON_IRI: error, MUNI_IRI: 2026}, published)

    def test_floor_above_current_year_makes_no_probe(self):
        result, session = resolve(
            {CANTON_IRI: 2023, MUNI_IRI: 2030}, {("municipality", 2027): 200}
        )
        self.assertEqual(result.municipality, "2030")
        self.assertEqual(result.details["municipality"]["source"], "live")
        urls = [c.args[0] for c in session.head.call_args_list]
        self.assertFalse(any("/municipality/" in u for u in urls))

    def test_live_below_configured_wins_when_probe_fails(self):
        result, _ = resolve(
            {CANTON_IRI: 2023, MUNI_IRI: 2025}, {("municipality", 2026): 503}
        )
        self.assertEqual(result.municipality, "2025")
        self.assertEqual(result.details["municipality"]["source"], "live")
        self.assertTrue(
            any(l.startswith("::warning::municipality") for l in result.log)
        )

    def test_live_below_configured_wins_when_probe_finds_nothing(self):
        result, _ = resolve({CANTON_IRI: 2023, MUNI_IRI: 2025}, {})
        self.assertEqual(result.municipality, "2025")
        self.assertEqual(result.details["municipality"]["source"], "live")
        self.assertTrue(
            any(l.startswith("::warning::municipality") for l in result.log)
        )

    def test_no_warning_for_successful_probe_with_empty_live(self):
        result, _ = resolve({}, {("canton", 2026): 200, ("municipality", 2026): 200})
        self.assertFalse(any(l.startswith("::warning::") for l in result.log))

    def test_probe_urls_use_reference_ids(self):
        _, session = resolve({}, {})
        urls = [c.args[0] for c in session.head.call_args_list]
        self.assertIn("https://geo.ld.admin.ch/boundaries/canton/geometry-g1/2:2027", urls)
        self.assertIn(
            "https://geo.ld.admin.ch/boundaries/municipality/geometry-g1/351:2027", urls
        )

    def test_levels_are_independent(self):
        result, _ = resolve(
            {MUNI_IRI: 2026},
            {("canton", 2027): 503, ("municipality", 2027): 200},
        )
        self.assertEqual(result.details["canton"]["source"], "configured")
        self.assertEqual(result.canton, "2023")
        self.assertEqual(result.details["municipality"]["source"], "probe")
        self.assertEqual(result.municipality, "2027")

    def test_notice_logged_for_each_level(self):
        result, _ = resolve({CANTON_IRI: 2023, MUNI_IRI: 2026}, {})
        notices = [line for line in result.log if line.startswith("::notice::")]
        self.assertEqual(len(notices), 2)
        self.assertIn("canton", notices[0])
        self.assertIn("2023", notices[0])
        self.assertIn("municipality", notices[1])
        self.assertIn("2026", notices[1])


if __name__ == "__main__":
    unittest.main()
