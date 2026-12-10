from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import ANY, Mock, call, patch

from rdflib import ConjunctiveGraph, Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF

from concept2sharedDimension.src.versioning.config import BASE_URI, TARGET_GRAPH
from concept2sharedDimension.src.versioning import status_reconciliation as recovery, utils
from concept2sharedDimension.src.versioning.utils import I14YAPIHelper, LindasAPIHelper


def concept(identifier, version, status):
    return {
        "id": f"{identifier}-{version}",
        "identifiers": [identifier],
        "version": version,
        "registrationStatus": status,
        "validFrom": "2020-01-01",
        "conceptType": "CodeList",
    }


def run_command(action, manifest="frozen.json"):
    with patch("sys.argv", ["status_reconciliation", action, "--manifest", str(manifest)]):
        recovery.main()


class StatusQueryTests(unittest.TestCase):
    def setUp(self):
        dataset = ConjunctiveGraph()
        self.graph = dataset.get_context(URIRef(TARGET_GRAPH))
        self.adms = Namespace("http://www.w3.org/ns/adms#")

        def query(sparql):
            result = dataset.query(sparql).serialize(format="json")
            return json.loads(result)["results"]["bindings"]

        query_patch = patch.object(LindasAPIHelper, "lindas_query", side_effect=query)
        query_patch.start()
        self.addCleanup(query_patch.stop)

    def add_version(self, version, status=None):
        schema = Namespace("http://schema.org/")
        version_link = Namespace("https://version.link/")
        pav = Namespace("http://purl.org/pav/")
        uri = URIRef(f"{BASE_URI}A/version/{version}")
        self.graph.add((uri, RDF.type, schema.DefinedTermSet))
        self.graph.add((uri, RDF.type, version_link.Version))
        self.graph.add((uri, schema.identifier, Literal("A")))
        self.graph.add((uri, pav.version, Literal(version)))
        if status:
            self.graph.add((uri, self.adms.status, Literal(status)))
        return uri

    def test_failed_metrics_trigger_targeted_repair_and_successful_recheck(self):
        old_uri = self.add_version("1.0", "Recorded")
        latest_uri = self.add_version("2.0", "Recorded")
        old = {
            **concept("A", "1.0", "Superseded"),
            "publisher": {"identifier": "CH1", "name": {"en": "Publisher"}},
            "name": {"en": "Concept"},
            "description": {"en": "Description"},
            "codeListEntries": [{"code": "X", "name": {"en": "Entry"}}],
        }
        latest = {**old, **concept("A", "2.0", "Recorded")}

        def delete(identifier):
            self.assertEqual("A", identifier)
            self.graph.remove((old_uri, None, None))
            self.graph.remove((latest_uri, None, None))

        def upload(path, target):
            self.assertEqual(TARGET_GRAPH, target)
            self.graph.parse(path, format="turtle")

        with tempfile.TemporaryDirectory() as directory:
            summary = Path(directory) / "summary"
            outputs = Path(directory) / "outputs"
            manifest = Path(directory) / "manifest.json"
            manifest.write_text(json.dumps({
                "schemaVersion": 1, "selectedConcepts": [latest, old], "versions": [old, latest],
            }), encoding="utf-8")
            with (
                patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(summary), GITHUB_OUTPUT=str(outputs)),
                patch.object(utils, "STATUSES", ["Recorded", "Superseded"]),
                patch.multiple(
                    I14YAPIHelper, local_id_concepts_map={}, local_identifier_concepts_map={},
                    source_inventory_loaded=False, source_registration_statuses=(), source_concept_status_counts={},
                ),
                patch.object(I14YAPIHelper, "get_version_list", wraps=I14YAPIHelper.get_version_list) as get_versions,
                patch.object(I14YAPIHelper, "get_protected_vocabulary_versions", return_value=set()),
                patch.object(LindasAPIHelper, "get_lindas_concept_versions", return_value={"A": ["1.0", "2.0"]}),
                patch.object(LindasAPIHelper, "delete_concept", side_effect=delete) as delete_concept,
                patch.object(LindasAPIHelper, "graphdb_upload_ttl", side_effect=upload),
                patch.object(recovery.subprocess, "run", side_effect=lambda args, **kw: Graph().parse(args[-1], format="turtle")),
            ):
                run_command("verify-initial", manifest)
                self.assertEqual("needs_reconciliation=true", outputs.read_text().strip())
                run_command("reconcile", manifest)
                get_versions.assert_called_once_with("A")
                delete_concept.assert_called_once_with("A")

            report = summary.read_text().splitlines()
            self.assertIn("## Concept source/LINDAS metrics", report)
            self.assertIn("## Concept source/LINDAS metrics after reconciliation", report)
            self.assertIn("| Superseded | 1 | 0 |", report)
            self.assertIn("| Superseded | 1 | 1 |", report)
        self.assertEqual({Literal("Superseded")}, set(self.graph.objects(old_uri, self.adms.status)))
        self.assertEqual({Literal("Recorded")}, set(self.graph.objects(latest_uri, self.adms.status)))

    def test_queries_count_and_group_version_statuses(self):
        self.add_version("1.0", "Recorded")
        self.add_version("2.0")
        self.assertEqual({"Recorded": 1, "Superseded": 0}, recovery.read_target_counts(["Recorded", "Superseded"]))
        self.assertEqual(
            {"A": {"1.0": {"Recorded"}, "2.0": set()}},
            LindasAPIHelper.get_lindas_concept_version_statuses(),
        )


class StatusWorkflowTests(unittest.TestCase):
    def test_persistent_mismatch_fails_the_reconcile_command(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(Path(directory) / "summary")),
            patch.object(I14YAPIHelper, "load_export_manifest"),
            patch.object(recovery, "reconcile_status_mismatches"),
            patch.object(I14YAPIHelper, "get_exported_concept_status_counts", return_value={"Recorded": 1}),
            patch.object(recovery, "read_target_counts", return_value={"Recorded": 2}),
            self.assertRaisesRegex(RuntimeError, "do not match after reconciliation"),
        ):
            run_command("reconcile")

    def test_matching_metrics_skip_reconciliation(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, GITHUB_OUTPUT=str(Path(directory) / "outputs")),
            patch.object(I14YAPIHelper, "load_export_manifest"),
            patch.object(recovery, "compare_metrics", return_value=True),
            patch.object(recovery, "reconcile_status_mismatches") as repair,
        ):
            run_command("verify-initial")
            self.assertEqual("needs_reconciliation=false", (Path(directory) / "outputs").read_text().strip())
            repair.assert_not_called()


class StatusRepairTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.source = {"A": [concept("A", "1.0", "Superseded")]}
        stack.enter_context(patch.object(I14YAPIHelper, "local_identifier_concepts_map", self.source))
        stack.enter_context(patch.object(
            I14YAPIHelper, "get_all_concepts", side_effect=lambda: [versions[-1] for versions in self.source.values()]
        ))
        self.protected = stack.enter_context(patch.object(I14YAPIHelper, "get_protected_vocabulary_versions", return_value=set()))
        self.lindas = stack.enter_context(patch.object(recovery, "LindasAPIHelper", autospec=True))
        self.lindas.get_lindas_concept_versions.return_value = {"A": ["1.0"]}
        self.lindas.get_lindas_concept_version_statuses.return_value = {"A": {"1.0": {"Recorded"}}}
        self.processor = stack.enter_context(patch.object(recovery, "VersionProcessor")).return_value
        self.processor.vm.graph.final_counts.return_value = (1, 1)
        self.validate = stack.enter_context(patch.object(recovery.subprocess, "run"))

    def test_repair_selects_only_changed_statuses_and_validates_before_deletion(self):
        self.source["A"].append(concept("A", "2.0", "Recorded"))
        self.source["B"] = [concept("B", "1.0", "Recorded")]
        self.lindas.get_lindas_concept_versions.return_value = {"A": ["1.0", "2.0"], "B": ["1.0"]}
        self.lindas.get_lindas_concept_version_statuses.return_value = {
            "A": {"1.0": {"Recorded"}, "2.0": {"Recorded"}}, "B": {"1.0": {"Recorded"}}
        }
        self.processor.vm.graph.final_counts.return_value = (1, 2)
        operations = Mock()
        operations.attach_mock(self.processor.process_new_concept, "generate")
        operations.attach_mock(self.processor.vm.close, "close")
        operations.attach_mock(self.validate, "validate")
        operations.attach_mock(self.lindas.delete_concept, "delete")
        operations.attach_mock(self.lindas.graphdb_upload_ttl, "upload")
        self.assertEqual(["A"], recovery.reconcile_status_mismatches())
        self.assertEqual(operations.mock_calls, [
            call.generate("A-2.0"), call.close(), call.validate(ANY, check=True), call.delete("A"), call.upload(ANY, TARGET_GRAPH)
        ])

    def test_validation_failure_happens_before_any_target_updates(self):
        self.validate.side_effect = subprocess.CalledProcessError(1, "rapper")
        with self.assertRaises(subprocess.CalledProcessError):
            recovery.reconcile_status_mismatches()
        self.lindas.delete_concept.assert_not_called()
        self.lindas.graphdb_upload_ttl.assert_not_called()

    def test_existing_version_without_valid_from_is_still_removed_before_reimport(self):
        self.lindas.get_lindas_concept_versions.return_value = {}
        self.assertEqual(["A"], recovery.reconcile_status_mismatches())
        self.lindas.delete_concept.assert_called_once_with("A")
        self.lindas.graphdb_upload_ttl.assert_called_once()

    def test_incomplete_target_query_fails_before_any_target_updates(self):
        self.lindas.get_lindas_concept_version_statuses.return_value = {}
        with self.assertRaisesRegex(RuntimeError, "status query omitted concept A"):
            recovery.reconcile_status_mismatches()
        self.lindas.delete_concept.assert_not_called()
        self.lindas.graphdb_upload_ttl.assert_not_called()

    def test_protected_concept_fails_before_any_target_updates(self):
        self.protected.return_value = {("A", "1.0")}
        with self.assertRaisesRegex(RuntimeError, "Cannot reconcile protected concept A"):
            recovery.reconcile_status_mismatches()
        self.lindas.delete_concept.assert_not_called()
        self.lindas.graphdb_upload_ttl.assert_not_called()


if __name__ == "__main__":
    unittest.main()
