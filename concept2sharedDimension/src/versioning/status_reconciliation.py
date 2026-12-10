"""Verify concept status metrics and repair mismatches after a failed comparison."""

import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .config import BASE_URI, TARGET_GRAPH
from .processor import VersionProcessor
from .utils import I14YAPIHelper, LindasAPIHelper


def read_target_counts(statuses):
    values = " ".join(json.dumps(status) for status in sorted(statuses))
    query = f'''\
PREFIX adms: <http://www.w3.org/ns/adms#>
PREFIX schema: <http://schema.org/>
PREFIX vl: <https://version.link/>
SELECT ?status (COUNT(DISTINCT ?concept_version) AS ?count)
WHERE {{
  GRAPH <{TARGET_GRAPH}> {{
    VALUES ?status {{ {values} }}
    ?concept_version a schema:DefinedTermSet, vl:Version ; adms:status ?status .
  }}
}}
GROUP BY ?status
ORDER BY ?status
'''
    counts = {status: 0 for status in statuses}
    for row in LindasAPIHelper.lindas_query(query):
        status = row["status"]["value"]
        if status not in counts:
            raise ValueError(f"Unexpected LINDAS concept status: {status}")
        counts[status] = int(row["count"]["value"])
        if counts[status] < 0:
            raise ValueError(f"Negative LINDAS count for status {status}")
    return counts


def compare_metrics(*, final=False):
    source_counts = I14YAPIHelper.get_exported_concept_status_counts()
    if not source_counts:
        raise RuntimeError("No source concept status metrics were recorded")
    target_counts = read_target_counts(source_counts)
    matches = target_counts == source_counts
    title = "## Concept source/LINDAS metrics"
    if final:
        title += " after reconciliation"
    summary = [title, "", "| Registration status | i14y versions | LINDAS versions |", "| --- | ---: | ---: |"]
    summary.extend(
        f"| {status} | {source_counts[status]} | {target_counts[status]} |"
        for status in sorted(source_counts)
    )
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
        output.write("\n".join(summary) + "\n")
    print(f"i14y concept versions by status: {source_counts}")
    print(f"LINDAS concept versions by status: {target_counts}")
    if final and not matches:
        raise RuntimeError("Concept source/LINDAS status metrics do not match after reconciliation")
    return matches


def reconcile_status_mismatches():
    """Prepare and validate replacement RDF before changing the target graph."""
    target_versions = LindasAPIHelper.get_lindas_concept_versions()
    target_statuses = LindasAPIHelper.get_lindas_concept_version_statuses()
    selected_by_identifier = {}
    for concept in I14YAPIHelper.get_all_concepts():
        identifier = concept["identifiers"][0]
        versions = set(target_versions.get(identifier, []))
        actual = target_statuses.get(identifier, {})
        missing = versions - set(actual)
        if missing:
            raise RuntimeError(
                f"LINDAS status query omitted concept {identifier} version(s): " + ", ".join(sorted(missing))
            )
        expected = I14YAPIHelper.get_exported_concept_version_statuses(identifier)
        if not expected:
            raise RuntimeError(f"Frozen inventory has no versions for concept {identifier}")
        if expected != actual:
            # One version ID is enough to regenerate all versions of this identifier.
            selected_by_identifier.setdefault(identifier, concept["id"])

    if not selected_by_identifier:
        print("No concept version status differences found; no reconciliation performed")
        return []

    identifiers = list(selected_by_identifier)
    existing = [
        identifier for identifier in identifiers
        if identifier in target_versions or identifier in target_statuses
    ]
    if existing:
        protected = I14YAPIHelper.get_protected_vocabulary_versions()
        for identifier in existing:
            versions = set(target_versions.get(identifier, [])) | set(target_statuses.get(identifier, {}))
            if any((identifier, version) in protected for version in versions):
                raise RuntimeError(f"Cannot reconcile protected concept {identifier}")

    print(f"Reconciling {len(identifiers)} concept(s): {', '.join(identifiers)}")
    with TemporaryDirectory() as directory:
        output = Path(directory) / "concept-status-reconciliation.ttl"
        processor = VersionProcessor(BASE_URI, output_file=output)
        try:
            for concept_id in selected_by_identifier.values():
                processor.process_new_concept(concept_id)
        finally:
            processor.vm.close()
        concept_count, version_count = processor.vm.graph.final_counts()
        if concept_count != len(identifiers) or version_count == 0:
            raise RuntimeError("Concept status reconciliation did not produce all selected concepts")
        subprocess.run(["rapper", "-i", "turtle", "-c", str(output)], check=True)
        for identifier in existing:
            if LindasAPIHelper.delete_concept(identifier) is False:
                raise RuntimeError(f"Cannot reconcile protected concept {identifier}")
        LindasAPIHelper.graphdb_upload_ttl(output, TARGET_GRAPH)
    return identifiers


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("verify-initial", "reconcile"))
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    I14YAPIHelper.load_export_manifest(args.manifest)
    if args.action == "reconcile":
        reconcile_status_mismatches()
        compare_metrics(final=True)
    else:
        matches = compare_metrics()
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print(f"needs_reconciliation={'false' if matches else 'true'}", file=output)


if __name__ == "__main__":
    main()
