import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from municipalities2lindas.src.geometry import GeometryYearError, ResolvedYears
from municipalities2lindas.src.main import main

FIXTURE = Path(__file__).parent / "fixtures" / "ech0071_v1_1_sample.xml"
CANTON_2026 = "geometry-g1/1:2026>"
RESOLVER = "municipalities2lindas.src.main.resolve_geometry_years"


class GeometryBuildTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.out = self.tmp / "m.nt"
        self.info = self.tmp / "i.json"
        self.shapes = self.tmp / "shapes"
        self.shapes.mkdir()
        # Stub shape: only satisfies --shapes-dir (real shapes flag fixture quirks).
        (self.shapes / "Absent.ttl").write_text(
            "PREFIX sh: <http://www.w3.org/ns/shacl#>\n"
            "[] sh:targetNode <https://example.org/absent> ; "
            "sh:property [ sh:path <https://example.org/p> ; sh:maxCount 0 ] .\n",
            encoding="utf-8",
        )

    def _build(self, env):
        buffer = io.StringIO()
        with patch.dict(os.environ, {"ECH0071_VERSION": "1.1", **env}, clear=True), redirect_stdout(buffer):
            code = main([
                "build", "--skip-version-geometries", "--source-file", str(FIXTURE), "--output", str(self.out),
                "--source-info", str(self.info), "--skip-count-check",
                "--shapes-dir", str(self.shapes),
                "--shacl-report", str(self.tmp / "report.ttl"),
            ])
        self.assertEqual(code, 0)
        return buffer.getvalue()

    def test_flag_off_makes_no_network_call(self):
        with patch(RESOLVER) as resolver:
            self._build({})
        resolver.assert_not_called()
        nt = self.out.read_text(encoding="utf-8")
        self.assertIn(CANTON_2026, nt)
        self.assertIn("municipality/geometry-g1/1:2026>", nt)
        self.assertNotIn("geometry_years", json.loads(self.info.read_text(encoding="utf-8")))

    def test_flag_on_uses_resolved_years(self):
        details = {
            "canton": {"year": "2026", "source": "probe", "configured": "2023", "live": "2023"},
            "municipality": {"year": "2027", "source": "probe", "configured": "2026", "live": None},
        }
        resolved = ResolvedYears("2026", "2027", details, ["::notice::picked 2026"])
        with patch(RESOLVER, return_value=resolved) as resolver:
            stdout = self._build({"GEOMETRY_YEAR_AUTODETECT": "true"})
        resolver.assert_called_once()
        nt = self.out.read_text(encoding="utf-8")
        self.assertIn(CANTON_2026, nt)
        self.assertNotIn(":2023>", nt)
        self.assertIn("municipality/geometry-g1/1:2027>", nt)
        self.assertNotIn("municipality/geometry-g1/1:2026>", nt)
        self.assertEqual(json.loads(self.info.read_text(encoding="utf-8"))["geometry_years"], details)
        self.assertIn("::notice::picked 2026", stdout)

    def test_invalid_configured_year_fails_fast(self):
        buffer = io.StringIO()
        env = {"GEOMETRY_YEAR_AUTODETECT": "true", "CANTON_GEOMETRY_YEAR": "2023a"}
        with patch.dict(os.environ, {"ECH0071_VERSION": "1.1", **env}, clear=True), redirect_stdout(buffer):
            code = main([
                "build", "--skip-version-geometries", "--source-file", str(FIXTURE), "--output", str(self.out),
                "--source-info", str(self.info), "--skip-count-check",
                "--shapes-dir", str(self.shapes),
                "--shacl-report", str(self.tmp / "report.ttl"),
            ])
        self.assertEqual(code, 1)
        self.assertIn("ERROR: invalid geometry year configuration", buffer.getvalue())
        self.assertIn("CANTON_GEOMETRY_YEAR", buffer.getvalue())
        self.assertFalse(self.out.exists())

    def test_unresolvable_year_fails_build(self):
        buffer = io.StringIO()
        env = {"GEOMETRY_YEAR_AUTODETECT": "true"}
        with patch(RESOLVER, side_effect=GeometryYearError("canton: both failed")), \
                patch.dict(os.environ, {"ECH0071_VERSION": "1.1", **env}, clear=True), redirect_stdout(buffer):
            code = main([
                "build", "--skip-version-geometries", "--source-file", str(FIXTURE), "--output", str(self.out),
                "--source-info", str(self.info), "--skip-count-check",
                "--shapes-dir", str(self.shapes),
                "--shacl-report", str(self.tmp / "report.ttl"),
            ])
        self.assertEqual(code, 1)
        self.assertIn("ERROR: cannot determine geometry year", buffer.getvalue())
        self.assertFalse(self.out.exists())
