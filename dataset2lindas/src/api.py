"""HTTP clients for i14y and LINDAS."""

from __future__ import annotations

import logging
import os
import random
from collections.abc import Mapping
from pathlib import Path
from time import sleep
from typing import Any
from urllib.parse import urlparse

import requests

from .config import DatasetConfig


logger = logging.getLogger(__name__)


class I14YDatasetsAPI:
    """Read-only client for the public DCAT dataset and dataservice endpoints."""

    def __init__(self, config: DatasetConfig, session: requests.Session | None = None):
        self.config = config
        self.session = session or requests.Session()
        self._dataservice_public_cache: dict[str, bool] = {}
        self._listed_dataservice_ids: set[str] | None = None

    def _get_json(self, url: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload, _ = self._get_json_with_headers(url, params=params)
        return payload

    def _get_json_with_headers(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        propagate_http_statuses: tuple[int, ...] = (),
    ) -> tuple[dict[str, Any], Mapping[str, str]]:
        headers = {"User-Agent": self.config.user_agent, "Accept": "application/json"}
        last_error: Exception | None = None
        for attempt in range(1, self.config.api_retries + 1):
            try:
                response = self.session.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=60,
                    verify=False if self.config.debug_local_test else True,
                )
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise ValueError(f"Unexpected JSON payload from {url}")
                return payload, response.headers
            except Exception as error:  # requests errors and invalid JSON are retried alike
                if (
                    isinstance(error, requests.HTTPError)
                    and error.response is not None
                    and error.response.status_code in propagate_http_statuses
                ):
                    raise
                last_error = error
                if attempt < self.config.api_retries:
                    sleep(random.uniform(1, 2))
        raise RuntimeError(f"i14y request failed after {self.config.api_retries} attempts: {url}") from last_error

    def get_all_datasets(self) -> list[dict[str, Any]]:
        """Fetch every page without filters and retain only the sync inventory fields."""
        datasets: list[dict[str, Any]] = []
        page = 1
        while True:
            payload = self._get_json(
                self.config.datasets_api_url,
                params={"page": page, "pageSize": self.config.page_size},
            )
            data = payload.get("data") or []
            if not isinstance(data, list):
                raise ValueError("GET /api/datasets returned a non-list data member")
            for dataset in data:
                if not isinstance(dataset, dict):
                    raise ValueError("GET /api/datasets returned a non-object dataset")
                system = dataset.get("system") or {}
                datasets.append(
                    {
                        "id": dataset.get("id"),
                        "identifiers": dataset.get("identifiers") or [],
                        "system": {"modifiedAt": system.get("modifiedAt")},
                    }
                )
            if not data or len(data) < self.config.page_size:
                break
            page += 1
        return datasets

    def get_structured_dataset_count(self) -> int:
        """Return the i14y inventory count for datasets that have a structure."""
        search_url = f"{self.config.datasets_api_url.rsplit('/', 1)[0]}/search"
        headers = {"User-Agent": self.config.user_agent, "Accept": "application/json"}
        params = {
            "structure": "WithStructure",
            "types": "Dataset",
            "page": 1,
            "pageSize": 25,
        }
        last_error: Exception | None = None
        for attempt in range(1, self.config.api_retries + 1):
            try:
                response = self.session.get(
                    search_url,
                    params=params,
                    headers=headers,
                    timeout=60,
                    verify=False if self.config.debug_local_test else True,
                )
                response.raise_for_status()
                raw_total = response.headers.get("x-paging-totalrows")
                if raw_total is None:
                    raise ValueError(f"i14y search response has no x-paging-totalrows header: {search_url}")
                total = int(raw_total)
                if total < 0:
                    raise ValueError(f"i14y search returned a negative x-paging-totalrows value: {raw_total}")
                return total
            except Exception as error:
                last_error = error
                if attempt < self.config.api_retries:
                    sleep(random.uniform(1, 2))
        raise RuntimeError(
            f"i14y structured-dataset count failed after {self.config.api_retries} attempts: {search_url}"
        ) from last_error

    def get_structured_dataset_identifiers(self) -> set[str]:
        """Return the complete, current i14y inventory of structured datasets.

        The set is used both for the frozen workflow metric and to reconcile
        structures that were added or removed without updating ``modifiedAt``.
        """
        search_url = f"{self.config.datasets_api_url.rsplit('/', 1)[0]}/search"
        # Omitting pagination lets the public API read from one search snapshot.
        payload, headers = self._get_json_with_headers(
            search_url,
            params={"structure": "WithStructure", "types": "Dataset"},
        )
        data = payload.get("data")
        if not isinstance(data, list):
            raise ValueError("GET /api/search returned a non-list data member")
        identifiers: set[str] = set()
        for dataset in data:
            if not isinstance(dataset, dict):
                raise ValueError("GET /api/search returned a non-object dataset")
            identifier = dataset.get("identifier")
            if not isinstance(identifier, str) or not identifier:
                raise ValueError("GET /api/search returned a structured dataset without an identifier")
            if identifier in identifiers:
                raise ValueError(f"GET /api/search returned duplicate structured dataset identifiers: {identifier!r}")
            identifiers.add(identifier)
        raw_total = headers.get("x-paging-totalrows")
        if raw_total is None:
            raise ValueError("GET /api/search returned no x-paging-totalrows header")
        try:
            total = int(raw_total)
        except (TypeError, ValueError) as error:
            raise ValueError(f"GET /api/search returned an invalid x-paging-totalrows header: {raw_total!r}") from error
        if total < 0:
            raise ValueError(f"GET /api/search returned a negative x-paging-totalrows value: {total}")
        if len(identifiers) != total:
            raise ValueError(
                "GET /api/search returned an inconsistent structured dataset inventory: "
                f"received {len(identifiers)} identifiers, x-paging-totalrows is {total}"
            )
        return identifiers

    def get_dataset(self, dataset_id: str) -> dict[str, Any]:
        payload = self._get_json(f"{self.config.datasets_api_url}/{dataset_id}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ValueError(f"GET /api/datasets/{dataset_id} returned no dataset")
        return data

    def get_dataset_structure_turtle(self, dataset_id: str) -> str | None:
        """Return the dataset SHACL Turtle, or ``None`` when i14y has no structure.

        A missing structure is the documented ``404`` outcome. Other HTTP failures
        are retried with the same policy as the JSON endpoints.
        """
        url = f"{self.config.datasets_api_url}/{dataset_id}/structures/exports/TTL"
        headers = {
            "User-Agent": self.config.user_agent,
            "Accept": "text/turtle; charset=utf-8, text/turtle, */*",
        }
        last_error: Exception | None = None
        for attempt in range(1, self.config.api_retries + 1):
            try:
                response = self.session.get(
                    url,
                    headers=headers,
                    timeout=60,
                    verify=False if self.config.debug_local_test else True,
                )
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                # The i14y TTL is UTF-8. Do not use requests.Response.text here:
                # it trusts a potentially incorrect charset advertised by the API
                # and turns e.g. "ä" into "Ã¤" before the Turtle parser sees it.
                return response.content.decode("utf-8")
            except Exception as error:
                last_error = error
                if attempt < self.config.api_retries:
                    sleep(random.uniform(1, 2))
        raise RuntimeError(
            f"i14y structure request failed after {self.config.api_retries} attempts: {url}"
        ) from last_error

    def _get_listed_dataservice_ids(self) -> set[str]:
        """Return all service IDs listed in the public i14y dataservice catalogue."""
        if self._listed_dataservice_ids is None:
            payload, headers = self._get_json_with_headers(
                self.config.dataservices_api_url, propagate_http_statuses=(401, 403)
            )
            services = payload.get("data")
            if not isinstance(services, list) or not services:
                raise ValueError("Cannot verify dataservice visibility against an empty or invalid i14y catalogue")
            ids = set()
            for service in services:
                service_id = service.get("id") if isinstance(service, dict) else None
                if not isinstance(service_id, str) or not service_id:
                    raise ValueError("Missing dataservice id in the public i14y catalogue")
                ids.add(service_id)
            if len(ids) != len(services) or headers.get("x-paging-totalrows") != str(len(ids)):
                raise ValueError("Cannot verify dataservice visibility against an incomplete i14y catalogue")
            self._listed_dataservice_ids = ids
        return self._listed_dataservice_ids

    def is_dataservice_public(self, dataservice_id: str) -> bool:
        if dataservice_id in self._dataservice_public_cache:
            return self._dataservice_public_cache[dataservice_id]

        try:
            payload, _ = self._get_json_with_headers(
                f"{self.config.dataservices_api_url}/{dataservice_id}",
                propagate_http_statuses=(401, 403, 404),
            )
        except requests.HTTPError as error:
            status = error.response.status_code
            if status != 404 and dataservice_id in self._get_listed_dataservice_ids():
                raise RuntimeError(f"i14y returned HTTP {status} for publicly listed dataservice {dataservice_id}") from error
            logger.warning("Omitting dcat:accessService for i14y dataservice %s (HTTP %s)", dataservice_id, status)
            public = False
        else:
            data = payload.get("data")
            if not isinstance(data, dict):
                raise ValueError(f"GET /api/dataservices/{dataservice_id} returned no dataservice")
            public = data.get("publicationLevel") == "Public"
        self._dataservice_public_cache[dataservice_id] = public
        return public


class LindasDatasetsAPI:
    """SPARQL and RDF-upload client limited to the dataset exporter namespace."""

    def __init__(self, config: DatasetConfig, session: requests.Session | None = None):
        self.config = config
        self.session = session or requests.Session()

    @property
    def _auth(self) -> tuple[str, str] | None:
        username = os.environ.get("STARDOG_USER", "")
        password = os.environ.get("STARDOG_PASSWORD", "")
        return (username, password) if username and password else None

    def query(self, sparql: str) -> list[dict[str, Any]]:
        response = self.session.post(
            self.config.lindas_query_url,
            data={"query": sparql},
            headers={
                "Accept": "application/sparql-results+json",
                "Accept-Encoding": "identity",
                "User-Agent": self.config.user_agent,
            },
            timeout=60,
            verify=False if self.config.debug_local_test else True,
        )
        response.raise_for_status()
        return response.json().get("results", {}).get("bindings", [])

    def get_existing_dataset_identifiers(self) -> set[str]:
        query = f'''\
PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dct: <http://purl.org/dc/terms/>
SELECT DISTINCT ?identifier
WHERE {{
  GRAPH <{self.config.target_graph}> {{
    ?dataset a dcat:Dataset ; 
             dct:identifier ?identifier .
  }}
}}'''
        return {
            value
            for row in self.query(query)
            if (value := row.get("identifier", {}).get("value"))
        }
    def get_existing_structured_dataset_identifiers(self) -> set[str]:
        """Return datasets that currently have the structure link emitted by this exporter."""
        query = f'''\
PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dct: <http://purl.org/dc/terms/>
SELECT DISTINCT ?identifier
WHERE {{
  GRAPH <{self.config.target_graph}> {{
    ?dataset a dcat:Dataset ;
             dct:identifier ?identifier ;
             dct:conformsTo ?structure .
    FILTER(
      isIRI(?structure) &&
      STR(?structure) = CONCAT(STR(?dataset), "/structure")
    )
  }}
}}'''
        return {
            value
            for row in self.query(query)
            if (value := row.get("identifier", {}).get("value"))
        }
    def _update_url(self) -> str:
        url = self.config.lindas_update_url.rstrip("/")
        if not url:
            raise ValueError("LINDAS_UPDATE_URL is required for updates")
        if "graphdb" in url.lower():
            return url if url.endswith("/statements") else f"{url}/statements"
        return url if url.endswith("/update") else f"{url}/update"

    def update(self, sparql: str) -> None:
        # Keep this aligned with the retry policy used by the concept exporter.
        # Dataset updates are DROP/DELETE operations and can safely be replayed
        # after a transient connection failure.
        retries = max(1, int(os.environ.get("GRAPHDB_UPDATE_RETRIES", "1")))
        backoff_min = float(os.environ.get("GRAPHDB_UPDATE_BACKOFF_MIN", "0.5"))
        backoff_max = float(os.environ.get("GRAPHDB_UPDATE_BACKOFF_MAX", "1.5"))

        for attempt in range(1, retries + 1):
            try:
                response = self.session.post(
                    self._update_url(),
                    data=sparql,
                    headers={"Content-Type": "application/sparql-update", "User-Agent": self.config.user_agent},
                    auth=self._auth,
                    timeout=300,
                    verify=False if self.config.debug_local_test else True,
                )
                response.raise_for_status()
                return
            except Exception:
                if attempt == retries:
                    raise
                sleep(random.uniform(backoff_min, backoff_max))
    def clear_graph(self) -> None:
        self.update(f"DROP SILENT GRAPH <{self.config.target_graph}>")

    def delete_dataset(self, identifier: str) -> None:
        """Remove one dataset through indexed external cleanup and local graph traversal."""
        dataset_uri = f"{self.config.dataset_uri_base}{identifier}"
        structure_uri = f"{dataset_uri}/structure"
        graph = self.config.target_graph

        def prefix_filter(node_variable: str) -> str:
            return (
                f'isIRI({node_variable}) && '
                f'STRSTARTS(STR({node_variable}), "{dataset_uri}")'
            )

        local_subgraph_path = """!(rdf:type|dct:publisher|dct:conformsTo|dcat:theme|
          dcat:accessRights|dcat:accessService|dcat:accessURL|
          dcat:downloadURL|dcat:landingPage|dct:relation|
          dct:isReferencedBy|foaf:page|schema:image|sh:path|
          sh:class|sh:datatype|owl:imports)*"""

        # _add_resources adds only an rdf:type triple to an external URI. Keep it
        # while another dataset or structure still owns that same resource.
        delete_orphaned_mapping_resource_types = f'''PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX schema: <http://schema.org/>
DELETE {{ GRAPH <{graph}> {{ ?resource rdf:type ?resource_type . }} }}
WHERE {{
  GRAPH <{graph}> {{
    VALUES (?owner_predicate ?resource_type) {{
      (dct:conformsTo dct:standard)
      (foaf:page foaf:Document)
      (schema:image schema:url)
      (dct:isReferencedBy rdfs:Resource)
      (dct:relation rdfs:Resource)
      (dcat:landingPage foaf:Document)
      (dcat:accessURL rdfs:Resource)
      (dcat:downloadURL rdfs:Resource)
    }}
    {{
      <{dataset_uri}> ?owner_predicate ?resource .
    }}
    UNION
    {{
      <{dataset_uri}> dcat:distribution ?distribution .
      ?distribution ?owner_predicate ?resource .
    }}
    FILTER(isIRI(?resource) && !({prefix_filter("?resource")}))
    ?resource rdf:type ?resource_type .
    FILTER NOT EXISTS {{
      {{
        ?other_dataset a dcat:Dataset ;
                       ?owner_predicate ?resource .
        FILTER(?other_dataset != <{dataset_uri}>)
      }}
      UNION
      {{
        ?other_dataset a dcat:Dataset ;
                       dcat:distribution ?other_distribution .
        ?other_distribution ?owner_predicate ?resource .
        FILTER(?other_dataset != <{dataset_uri}>)
      }}
      UNION
      {{
        ?other_structure dct:hasPart ?resource .
        FILTER(?other_structure != <{structure_uri}>)
      }}
    }}
  }}
}}'''
        delete_orphaned_structure_parts = f'''\
PREFIX dct: <http://purl.org/dc/terms/>
DELETE {{ GRAPH <{graph}> {{ ?part ?p ?o . }} }}
WHERE {{
  GRAPH <{graph}> {{
    <{dataset_uri}> dct:conformsTo <{structure_uri}> .
    <{structure_uri}> dct:hasPart ?part .
    FILTER(isIRI(?part) && !({prefix_filter("?part")}))
    FILTER NOT EXISTS {{
      ?other_structure dct:hasPart ?part .
      FILTER(?other_structure != <{structure_uri}>)
    }}
    ?part ?p ?o .
  }}
}}'''
        delete_local_subgraph = f'''\
PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX schema: <http://schema.org/>
PREFIX sh: <http://www.w3.org/ns/shacl#>
DELETE {{ GRAPH <{graph}> {{ ?s ?p ?o . }} }}
WHERE {{
  GRAPH <{graph}> {{
    BIND(<{dataset_uri}> AS ?dataset)
    {{
      BIND(?dataset AS ?s)
    }}
    UNION
    {{
      ?dataset ?root_predicate ?start .
      FILTER(isIRI(?start) && STRSTARTS(STR(?start), STR(?dataset)))
      ?start {local_subgraph_path} ?s .
      FILTER(isIRI(?s) && STRSTARTS(STR(?s), STR(?dataset)))
    }}
    ?s ?p ?o .
  }}
}}'''
        delete_catalog_membership = f'''\
PREFIX dcat: <http://www.w3.org/ns/dcat#>
DELETE DATA {{
  GRAPH <{graph}> {{
    <{self.config.catalog_uri}> dcat:dataset <{dataset_uri}> .
  }}
}}'''

        # The backend prunes every structure triple that is not reachable from
        # its root. Follow that local closure instead of scanning all subjects.
        self.update(delete_orphaned_mapping_resource_types)
        self.update(delete_orphaned_structure_parts)
        self.update(delete_local_subgraph)
        self.update(delete_catalog_membership)
    def delete_orphaned_publisher_agents(self) -> None:
        """Remove i14y publisher agents with no remaining dataset or concept owner."""
        graph = self.config.target_graph
        agent_base = self.config.agent_uri_base
        self.update(f'''\
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
DELETE {{ GRAPH <{graph}> {{ ?agent ?p ?o . }} }}
WHERE {{
  GRAPH <{graph}> {{
    ?agent a foaf:Agent ;
           ?p ?o .
    FILTER(isIRI(?agent) && STRSTARTS(STR(?agent), "{agent_base}"))
    FILTER NOT EXISTS {{
      ?owner dct:publisher ?agent .
    }}
  }}
}}''')
    def upload_turtle(self, file_path: str | Path) -> None:
        """Upload a Turtle artifact transactionally on Stardog and directly on GraphDB."""
        path = Path(file_path)
        update_url = self._update_url()
        headers = {"Content-Type": "text/turtle", "User-Agent": self.config.user_agent}

        if "graphdb" in update_url.lower():
            with path.open("rb") as stream:
                response = self.session.post(
                    update_url,
                    data=stream,
                    headers=headers,
                    params={"context": f"<{self.config.target_graph}>"},
                    auth=self._auth,
                    timeout=1800,
                    verify=False if self.config.debug_local_test else True,
                )
            if response.status_code != 204:
                raise RuntimeError(f"GraphDB upload failed: {response.status_code} {response.text}")
            return

        parsed = urlparse(self.config.lindas_update_url)
        parts = [part for part in parsed.path.split("/") if part]
        if not parts:
            raise ValueError("LINDAS_UPDATE_URL must include the Stardog database name")
        database = parts[-1]
        server_root = parsed._replace(path="/" + "/".join(parts[:-1])).geturl().rstrip("/")
        begin_url = f"{server_root}/{database}/transaction/begin"
        begin = self.session.post(
            begin_url,
            headers={"User-Agent": self.config.user_agent},
            auth=self._auth,
            timeout=300,
            verify=False if self.config.debug_local_test else True,
        )
        begin.raise_for_status()
        transaction = begin.text.strip('"')
        add_url = f"{server_root}/{database}/{transaction}/add"
        commit_url = f"{server_root}/{database}/transaction/commit/{transaction}"
        rollback_url = f"{server_root}/{database}/transaction/rollback/{transaction}"
        try:
            with path.open("rb") as stream:
                add = self.session.post(
                    add_url,
                    data=stream,
                    headers=headers,
                    params={"graph-uri": self.config.target_graph},
                    auth=self._auth,
                    timeout=1800,
                    verify=False if self.config.debug_local_test else True,
                )
            if add.status_code not in (200, 204):
                raise RuntimeError(f"Stardog upload failed: {add.status_code} {add.text}")
            commit = self.session.post(
                commit_url,
                headers={"User-Agent": self.config.user_agent},
                auth=self._auth,
                timeout=300,
                verify=False if self.config.debug_local_test else True,
            )
            commit.raise_for_status()
        except Exception:
            self.session.post(
                rollback_url,
                headers={"User-Agent": self.config.user_agent},
                auth=self._auth,
                timeout=300,
                verify=False if self.config.debug_local_test else True,
            )
            raise
