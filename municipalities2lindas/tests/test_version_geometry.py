import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
from rdflib import URIRef
from rdflib.namespace import RDF

from municipalities2lindas.src.lindas import GeometryLookupError, LindasClient
from municipalities2lindas.src.main import main
from municipalities2lindas.src.mapper import GEO, VL
from municipalities2lindas.src.version_geometry import (
    VersionGeometryError,
    fetch_published,
    generated_versions,
    resolve_version_geometries,
    version_geometry_triples,
)
from municipalities2lindas.tests.helpers import make_test_config

GEOMETRY = "https://geo.ld.admin.ch/boundaries/municipalityversion/geometry/"
VERSION = "https://ld.admin.ch/municipality/version/"
FIXTURE = Path(__file__).parent / "fixtures" / "ech0071_v1_1_sample.xml"


def session_returning(*iris):
    session = MagicMock()
    session.post.return_value.json.return_value = {
        "results": {"bindings": [{"g": {"value": iri}} for iri in iris]}
    }
    return session


def links(count, date="2026-01-01"):
    return {str(i): f"{GEOMETRY}{i}:{date}" for i in range(count)}


def resolve(published, live, minimum=2, versions=None):
    """Each argument is a mapping, or an exception that the lookup raises."""
    if versions is None:
        versions = {str(i) for i in range(1000)}
    client = MagicMock()
    client.fetch_version_geometries.side_effect = [live]
    with patch(
        "municipalities2lindas.src.version_geometry.fetch_published", side_effect=[published]
    ):
        return resolve_version_geometries(
            make_test_config(), versions, client=client, minimum=minimum
        )


class FetchPublishedTest(unittest.TestCase):
    def test_latest_date_wins_per_version(self):
        session = session_returning(
            f"{GEOMETRY}1:1974-01-01", f"{GEOMETRY}1:1850-01-01", f"{GEOMETRY}2:1850-01-01"
        )
        self.assertEqual(
            fetch_published(make_test_config(), session),
            {"1": f"{GEOMETRY}1:1974-01-01", "2": f"{GEOMETRY}2:1850-01-01"},
        )

    def test_unexpected_iris_are_ignored(self):
        session = session_returning(f"{GEOMETRY}1", "https://example.org/x:2026-01-01")
        self.assertEqual(fetch_published(make_test_config(), session), {})

    def test_unreadable_body_raises(self):
        session = MagicMock()
        session.post.return_value.json.side_effect = ValueError("html")
        with self.assertRaises(GeometryLookupError):
            fetch_published(make_test_config(), session)


class LiveLookupTest(unittest.TestCase):
    def test_links_are_keyed_by_history_id(self):
        session = MagicMock()
        session.post.return_value.json.return_value = {
            "results": {"bindings": [
                {"v": {"value": f"{VERSION}7"}, "g": {"value": f"{GEOMETRY}7:2026-01-01"}}
            ]}
        }
        client = LindasClient(make_test_config(), session)
        self.assertEqual(client.fetch_version_geometries(), {"7": f"{GEOMETRY}7:2026-01-01"})


class ResolveTest(unittest.TestCase):
    def test_published_links_replace_live_ones(self):
        result = resolve(links(3), links(3, "1850-01-01"))
        self.assertEqual((result.links, result.source), (links(3), "swisstopo"))

    def test_live_link_is_kept_for_a_version_missing_from_the_answer(self):
        published = links(101)
        del published["0"]
        live = links(100, "1850-01-01")
        result = resolve(published, live)
        self.assertEqual(result.links, {**published, "0": live["0"]})
        self.assertEqual(result.source, "swisstopo")
        self.assertIn("::warning::", result.log[0])
        self.assertIn("1 live", result.log[0])

    def test_live_links_of_removed_versions_are_not_kept_or_counted(self):
        current = {str(i) for i in range(50)}
        result = resolve(links(50), links(100, "1850-01-01"), versions=current)
        self.assertEqual((result.links, result.source, result.log), (links(50), "swisstopo", []))
        fallback = resolve(requests.ConnectionError("down"), links(100), versions=current)
        self.assertEqual(fallback.links, links(50))
        self.assertIn("keeping 50 live links", fallback.log[0])

    def test_failed_lookup_keeps_live_links(self):
        result = resolve(requests.ConnectionError("down"), links(3))
        self.assertEqual((result.links, result.source), (links(3), "live"))
        self.assertTrue(result.log[0].startswith("::warning::"))

    def test_too_few_results_keep_live_links(self):
        self.assertEqual(resolve(links(1), links(3)).source, "live")

    def test_drop_against_live_keeps_live_links(self):
        self.assertEqual(resolve(links(94), links(100)).source, "live")
        self.assertEqual(resolve(links(95), links(100)).source, "swisstopo")

    def test_unlinked_results_do_not_hide_lost_live_links(self):
        published = links(110)
        for i in range(10):
            del published[str(i)]
        result = resolve(published, links(100))
        self.assertEqual((result.links, result.source), (links(100), "live"))
        self.assertIn("90 of 100 live", result.log[0])

    def test_too_few_results_and_empty_graph_links_nothing_partial(self):
        result = resolve(links(1), {})
        self.assertEqual((result.links, result.source), ({}, "live"))

    def test_unknown_live_links_raise_even_if_swisstopo_answers(self):
        for error in (requests.ConnectionError("down"), GeometryLookupError("bad")):
            with self.subTest(error=error), self.assertRaises(VersionGeometryError):
                resolve(links(3), error)


class TriplesTest(unittest.TestCase):
    def test_only_generated_versions_with_a_geometry_are_linked(self):
        graph = {
            (URIRef(f"{VERSION}1"), RDF.type, VL.Version),
            (URIRef(f"{VERSION}2"), RDF.type, VL.Version),
            (URIRef("https://ld.admin.ch/district/version/3"), RDF.type, VL.Version),
        }
        published = {"1": f"{GEOMETRY}1:2026-01-01", "3": "x", "9": "y"}
        self.assertEqual(
            version_geometry_triples(generated_versions(graph), published),
            {(URIRef(f"{VERSION}1"), GEO.hasGeometry, URIRef(f"{GEOMETRY}1:2026-01-01"))},
        )


class BuildTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        shapes = self.tmp / "shapes"
        shapes.mkdir()
        (shapes / "Absent.ttl").write_text(
            "PREFIX sh: <http://www.w3.org/ns/shacl#>\n"
            "[] sh:targetNode <https://example.org/absent> ; "
            "sh:property [ sh:path <https://example.org/p> ; sh:maxCount 0 ] .\n",
            encoding="utf-8",
        )
        self.argv = [
            "build", "--source-file", str(FIXTURE), "--output", str(self.tmp / "m.nt"),
            "--source-info", str(self.tmp / "i.json"), "--skip-count-check",
            "--shapes-dir", str(shapes), "--shacl-report", str(self.tmp / "r.ttl"),
        ]

    def _build(self, **patched):
        buffer = io.StringIO()
        with patch.dict(os.environ, {"ECH0071_VERSION": "1.1"}, clear=True), patch(
            "municipalities2lindas.src.main.resolve_version_geometries", **patched
        ), redirect_stdout(buffer):
            return main(self.argv), buffer.getvalue()

    def test_links_and_report(self):
        result = MagicMock(links={"11024": f"{GEOMETRY}11024:2026-01-01"}, source="swisstopo", log=[])
        code, stdout = self._build(return_value=result)
        self.assertEqual(code, 0)
        nt = (self.tmp / "m.nt").read_text(encoding="utf-8")
        report = json.loads((self.tmp / "i.json").read_text(encoding="utf-8"))["version_geometries"]
        self.assertEqual(report["source"], "swisstopo")
        self.assertEqual(nt.count(GEOMETRY), report["linked"])
        self.assertIn(f"version geometries: {report['linked']} linked", stdout)

    def test_failure_fails_the_build(self):
        code, stdout = self._build(side_effect=VersionGeometryError("down"))
        self.assertEqual(code, 1)
        self.assertIn("ERROR: cannot determine version geometries", stdout)


if __name__ == "__main__":
    unittest.main()
