from __future__ import annotations

import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import requests
from rdflib import ConjunctiveGraph, URIRef
from rdflib.namespace import DCAT, DCTERMS, RDF, RDFS

from dataset2lindas.src.api import I14YDatasetsAPI, LindasDatasetsAPI
from dataset2lindas.src.config import DatasetConfig


def make_config() -> DatasetConfig:
    return DatasetConfig(
        datasets_api_url="https://api.example/datasets",
        dataservices_api_url="https://api.example/dataservices",
        lindas_query_url="https://lindas.example/query",
        lindas_update_url="https://lindas.example/lindas",
        target_graph="https://lindas.example/graph",
        dataset_uri_base="https://register.ld.admin.ch/i14y/dataset/",
        dataservice_uri_base="https://register.ld.admin.ch/i14y/dataservice/",
        catalog_uri="https://register.ld.admin.ch/i14y/catalog/datasets",
        create_dataset_catalog=False,
        clear_graph=False,
        debug_local_test=False,
        page_size=2,
        api_retries=1,
        modified_lookback_hours=24,
        output_file_name="datasets.ttl",
        user_agent="tests",
    )


class Response:
    def __init__(self, payload=None, *, text="", content=None, status_code=204, headers=None):
        self.payload = payload or {}
        self.status_code = status_code
        self.text = text
        self.content = content if content is not None else text.encode("utf-8")
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)

    def json(self):
        return self.payload


class Session:
    def __init__(self):
        self.get_calls = []
        self.post_calls = []

    def get(self, url, **kwargs):
        self.get_calls.append((url, kwargs))
        page = (kwargs.get("params") or {}).get("page")
        payloads = {
            1: {"data": [{"id": "1"}, {"id": "2"}]},
            2: {"data": [{"id": "3"}]},
        }
        return Response(payloads.get(page, {"data": {"publicationLevel": "Public"}}))

    def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        return Response()


class ApiTests(unittest.TestCase):
    def test_missing_dataservice_warns_once_without_reading_the_catalogue(self):
        session = Mock(spec=Session)
        session.get.return_value = Response(status_code=404)
        api = I14YDatasetsAPI(replace(make_config(), api_retries=2), session)
        with self.assertLogs(I14YDatasetsAPI.__module__, level="WARNING") as logs:
            self.assertFalse(api.is_dataservice_public("missing"))
            self.assertFalse(api.is_dataservice_public("missing"))
        self.assertEqual(1, len(logs.records))
        self.assertIn("missing (HTTP 404)", logs.records[0].getMessage())
        session.get.assert_called_once()

    def test_access_denials_require_absence_from_the_public_catalogue(self):
        session = Mock(spec=Session)
        session.get.side_effect = [
            Response(status_code=401),
            Response({"data": [{"id": "listed"}]}, headers={"x-paging-totalrows": "1"}),
            Response(status_code=403),
            Response(status_code=403),
            Response({"data": {"publicationLevel": "Public"}}),
        ]
        config = make_config()
        api = I14YDatasetsAPI(config, session)
        with self.assertLogs(I14YDatasetsAPI.__module__, level="WARNING") as logs:
            self.assertFalse(api.is_dataservice_public("private"))
            self.assertFalse(api.is_dataservice_public("private"))
            self.assertFalse(api.is_dataservice_public("internal"))
        self.assertEqual(2, len(logs.records))
        self.assertIn("private (HTTP 401)", logs.records[0].getMessage())
        self.assertIn("internal (HTTP 403)", logs.records[1].getMessage())
        with self.assertRaisesRegex(RuntimeError, "HTTP 403.*listed"):
            api.is_dataservice_public("listed")
        self.assertTrue(api.is_dataservice_public("listed"))
        self.assertEqual(
            [config.dataservices_api_url + suffix for suffix in ("/private", "", "/internal", "/listed", "/listed")],
            [call.args[0] for call in session.get.call_args_list],
        )

    def test_access_denial_fails_if_the_public_catalogue_cannot_confirm_absence(self):
        cases = [
            (Response(status_code=401), requests.HTTPError),
            (Response({"data": []}, headers={"x-paging-totalrows": "0"}), ValueError),
            (Response({"data": [{"id": "first"}]}, headers={"x-paging-totalrows": "2"}), ValueError),
            (Response({"data": [{}]}, headers={"x-paging-totalrows": "1"}), ValueError),
        ]
        for catalogue, expected_error in cases:
            with self.subTest(catalogue=catalogue.payload, status=catalogue.status_code):
                session = Mock(spec=Session)
                session.get.side_effect = [Response(status_code=401), catalogue]
                api = I14YDatasetsAPI(make_config(), session)
                with self.assertRaises(expected_error):
                    api.is_dataservice_public("service")

    def test_dataservice_outage_retries_and_is_not_cached_as_private(self):
        session = Mock(spec=Session)
        session.get.side_effect = [
            Response(status_code=503), Response(status_code=503),
            Response({"data": {"publicationLevel": "Public"}}, status_code=200),
        ]
        api = I14YDatasetsAPI(replace(make_config(), api_retries=2), session)
        with patch("dataset2lindas.src.api.sleep") as sleep:
            with self.assertRaises(RuntimeError):
                api.is_dataservice_public("service")
            sleep.assert_called_once()
        self.assertTrue(api.is_dataservice_public("service"))
        self.assertTrue(api.is_dataservice_public("service"))
        self.assertEqual(3, session.get.call_count)

    def test_dataset_listing_paginates_without_filters(self):
        session = Session()
        datasets = I14YDatasetsAPI(make_config(), session).get_all_datasets()
        self.assertEqual(["1", "2", "3"], [dataset["id"] for dataset in datasets])
        self.assertEqual(
            {"page": 1, "pageSize": 2}, session.get_calls[0][1]["params"]
        )
        self.assertEqual(
            {"page": 2, "pageSize": 2}, session.get_calls[1][1]["params"]
        )

    def test_structured_dataset_count_uses_i14y_search_header(self):
        class SearchSession(Session):
            def get(self, url, **kwargs):
                self.get_calls.append((url, kwargs))
                return Response(headers={"x-paging-totalrows": "989"})

        session = SearchSession()
        count = I14YDatasetsAPI(make_config(), session).get_structured_dataset_count()

        self.assertEqual(989, count)
        self.assertEqual("https://api.example/search", session.get_calls[0][0])
        self.assertEqual(
            {"structure": "WithStructure", "types": "Dataset", "page": 1, "pageSize": 25},
            session.get_calls[0][1]["params"],
        )

    def test_structured_dataset_identifiers_fetch_the_unpaginated_search_inventory(self):
        class SearchSession(Session):
            def get(self, url, **kwargs):
                self.get_calls.append((url, kwargs))
                return Response({"data": [
                    {"identifier": "FIRST"}, {"identifier": "SECOND"}, {"identifier": "THIRD"},
                ]}, headers={"x-paging-totalrows": "3"})

        session = SearchSession()
        identifiers = I14YDatasetsAPI(make_config(), session).get_structured_dataset_identifiers()

        self.assertEqual({"FIRST", "SECOND", "THIRD"}, identifiers)
        self.assertEqual("https://api.example/search", session.get_calls[0][0])
        self.assertEqual(
            {"structure": "WithStructure", "types": "Dataset"},
            session.get_calls[0][1]["params"],
        )
        self.assertEqual(1, len(session.get_calls))

    def test_structured_inventory_checks_total_header_against_response(self):
        class SearchSession(Session):
            def __init__(self, data, headers):
                super().__init__()
                self.data = data
                self.headers = headers

            def get(self, url, **kwargs):
                self.get_calls.append((url, kwargs))
                return Response({"data": self.data}, headers=self.headers)

        data = [{"identifier": "FIRST"}, {"identifier": "SECOND"}]
        cases = [
            ({}, "no x-paging-totalrows header"),
            ({"x-paging-totalrows": "invalid"}, "invalid x-paging-totalrows header"),
            ({"x-paging-totalrows": "-1"}, "negative x-paging-totalrows value"),
            ({"x-paging-totalrows": "3"}, "received 2 identifiers, x-paging-totalrows is 3"),
            ({"x-paging-totalrows": "1"}, "received 2 identifiers, x-paging-totalrows is 1"),
        ]
        for headers, expected in cases:
            with self.subTest(headers=headers), self.assertRaisesRegex(ValueError, expected):
                I14YDatasetsAPI(make_config(), SearchSession(data, headers)).get_structured_dataset_identifiers()

        empty = SearchSession([], {"x-paging-totalrows": "0"})
        self.assertEqual(set(), I14YDatasetsAPI(make_config(), empty).get_structured_dataset_identifiers())

    def test_structured_inventory_rejects_duplicate_identifiers(self):
        class SearchSession(Session):
            def get(self, url, **kwargs):
                self.get_calls.append((url, kwargs))
                return Response({"data": [{"identifier": "FIRST"}, {"identifier": "FIRST"}]})

        session = SearchSession()
        with self.assertRaisesRegex(ValueError, "duplicate structured dataset identifiers: 'FIRST'"):
            I14YDatasetsAPI(make_config(), session).get_structured_dataset_identifiers()
        self.assertEqual(1, len(session.get_calls))

    def test_structured_inventory_rejects_missing_or_invalid_data(self):
        class SearchSession(Session):
            def __init__(self, payload):
                super().__init__()
                self.payload = payload

            def get(self, url, **kwargs):
                self.get_calls.append((url, kwargs))
                return Response(self.payload)

        for payload in ({}, {"data": None}, {"data": {}}, {"data": "invalid"}):
            with self.subTest(payload=payload), self.assertRaisesRegex(ValueError, "non-list data member"):
                session = SearchSession(payload)
                I14YDatasetsAPI(make_config(), session).get_structured_dataset_identifiers()

    def test_structured_inventory_rejects_invalid_records(self):
        class SearchSession(Session):
            def get(self, url, **kwargs):
                self.get_calls.append((url, kwargs))
                return Response({"data": [{"identifier": ""}]})

        session = SearchSession()
        with patch("dataset2lindas.src.api.sleep") as sleep:
            with self.assertRaisesRegex(ValueError, "without an identifier"):
                I14YDatasetsAPI(make_config(), session).get_structured_dataset_identifiers()

        self.assertEqual(1, len(session.get_calls))
        sleep.assert_not_called()

    def test_existing_datasets_reads_dct_identifier_without_uri_prefix_filter(self):
        api = LindasDatasetsAPI(make_config(), Session())
        queries = []

        def query(sparql):
            queries.append(sparql)
            return [
                {"identifier": {"value": "DATASET_1"}},
                {"identifier": {"value": "DATASET_2"}},
            ]

        api.query = query
        self.assertEqual({"DATASET_1", "DATASET_2"}, api.get_existing_dataset_identifiers())
        self.assertIn("dct:identifier ?identifier", queries[0])
        self.assertNotIn("STRSTARTS", queries[0])

    def test_existing_structures_use_the_dataset_to_structure_link(self):
        api = LindasDatasetsAPI(make_config(), Session())
        queries = []

        def query(sparql):
            queries.append(sparql)
            return [{"identifier": {"value": "DATASET_1"}}]

        api.query = query
        self.assertEqual({"DATASET_1"}, api.get_existing_structured_dataset_identifiers())
        self.assertIn("dct:conformsTo ?structure", queries[0])
        self.assertIn('CONCAT(STR(?dataset), "/structure")', queries[0])
    def test_dataset_structure_returns_turtle_and_treats_404_as_absence(self):
        class StructureSession(Session):
            def get(self, url, **kwargs):
                self.get_calls.append((url, kwargs))
                if url.endswith("/missing/structures/exports/TTL"):
                    return Response(status_code=404)
                return Response(
                    text='incorrect charset: Zusatzstimmen_unverÃ¤nderte_Wahlzettel',
                    content=(
                        '<https://example.org/shape> a '
                        '<http://www.w3.org/ns/shacl#NodeShape> ; '
                        '<http://www.w3.org/ns/shacl#name> "Zusatzstimmen_'
                        'unveränderte_Wahlzettel"@de .'
                    ).encode("utf-8"),
                )

        session = StructureSession()
        api = I14YDatasetsAPI(make_config(), session)
        turtle = api.get_dataset_structure_turtle("present")
        self.assertIn("NodeShape", turtle)
        self.assertIn("Zusatzstimmen_unveränderte_Wahlzettel", turtle)
        self.assertNotIn("Zusatzstimmen_unverÃ¤nderte_Wahlzettel", turtle)
        self.assertIsNone(api.get_dataset_structure_turtle("missing"))
        self.assertEqual(
            "https://api.example/datasets/present/structures/exports/TTL",
            session.get_calls[0][0],
        )
        self.assertIn("text/turtle", session.get_calls[0][1]["headers"]["Accept"])
        self.assertIn("charset=utf-8", session.get_calls[0][1]["headers"]["Accept"])

    def test_clear_graph_retries_transient_update_failures(self):
        class FlakySession(Session):
            def post(self, url, **kwargs):
                self.post_calls.append((url, kwargs))
                if len(self.post_calls) == 1:
                    raise ConnectionError("temporary GraphDB disconnect")
                return Response()

        session = FlakySession()
        api = LindasDatasetsAPI(make_config(), session)
        with patch.dict(os.environ, {"GRAPHDB_UPDATE_RETRIES": "2"}), patch(
            "dataset2lindas.src.api.sleep"
        ) as sleep:
            api.clear_graph()

        self.assertEqual(2, len(session.post_calls))
        self.assertEqual("DROP SILENT GRAPH <https://lindas.example/graph>", session.post_calls[0][1]["data"])
        self.assertEqual(1, sleep.call_count)
    def test_dataset_deletion_cleans_last_owned_external_mapping_types(self):
        session = Session()
        client = LindasDatasetsAPI(make_config(), session)

        client.delete_dataset("DATASET_1")

        updates = [call[1]["data"] for call in session.post_calls]
        self.assertEqual(4, len(updates))
        mapping_cleanup, external_cleanup, local_cleanup, catalog_cleanup = updates
        self.assertIn("VALUES (?owner_predicate ?resource_type)", mapping_cleanup)
        self.assertIn("(dcat:accessURL rdfs:Resource)", mapping_cleanup)
        self.assertIn("(foaf:page foaf:Document)", mapping_cleanup)
        self.assertIn("?resource rdf:type ?resource_type", mapping_cleanup)
        self.assertIn("?other_structure dct:hasPart ?resource", mapping_cleanup)

        self.assertIn("dct:hasPart ?part", external_cleanup)
        self.assertIn("FILTER NOT EXISTS", external_cleanup)
        self.assertIn("?part ?p ?o", external_cleanup)

        self.assertIn("BIND(<https://register.ld.admin.ch/i14y/dataset/DATASET_1> AS ?dataset)", local_cleanup)
        self.assertIn("?dataset ?root_predicate ?start", local_cleanup)
        self.assertIn("?start !(rdf:type|dct:publisher|dct:conformsTo", local_cleanup)
        self.assertIn("STRSTARTS(STR(?s), STR(?dataset))", local_cleanup)
        self.assertNotIn("FILTER(isIRI(?o)", local_cleanup)

        self.assertIn("DELETE DATA", catalog_cleanup)
        self.assertIn("dcat:dataset", catalog_cleanup)
    def test_mapping_resource_type_is_removed_only_with_its_last_dataset_owner(self):
        config = make_config()
        graph = ConjunctiveGraph()
        target = graph.get_context(URIRef(config.target_graph))
        first_dataset = URIRef(f"{config.dataset_uri_base}FIRST")
        second_dataset = URIRef(f"{config.dataset_uri_base}SECOND")
        shared_url = URIRef("https://example.org/shared-download")

        for dataset in (first_dataset, second_dataset):
            target.add((dataset, RDF.type, DCAT.Dataset))
            target.add((dataset, DCTERMS.relation, shared_url))
        target.add((shared_url, RDF.type, RDFS.Resource))

        first_session = Session()
        LindasDatasetsAPI(config, first_session).delete_dataset("FIRST")
        graph.update(first_session.post_calls[0][1]["data"])
        self.assertIn((shared_url, RDF.type, RDFS.Resource), target)

        # The remaining updates delete the local FIRST subgraph. RDFLib's
        # property-path UPDATE evaluator is broader than GraphDB's, so model
        # that local phase directly and keep this test focused on ownership.
        target.remove((first_dataset, None, None))

        second_session = Session()
        LindasDatasetsAPI(config, second_session).delete_dataset("SECOND")
        graph.update(second_session.post_calls[0][1]["data"])
        self.assertNotIn((shared_url, RDF.type, RDFS.Resource), target)
    def test_orphaned_publisher_cleanup_is_limited_to_unreferenced_i14y_agents(self):
        session = Session()
        api = LindasDatasetsAPI(make_config(), session)
        api.delete_orphaned_publisher_agents()
        update = session.post_calls[0][1]["data"]

        self.assertIn("?agent a foaf:Agent", update)
        self.assertIn("https://register.ld.admin.ch/i14y/agent/", update)
        self.assertIn("?owner dct:publisher ?agent", update)
        self.assertIn("FILTER NOT EXISTS", update)
        self.assertNotIn("STRSTARTS(STR(?o)", update)
if __name__ == "__main__":
    unittest.main()
