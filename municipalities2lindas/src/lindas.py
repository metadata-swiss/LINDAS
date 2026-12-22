"""LINDAS client: fetch the live graph, replace it via GraphDB, verify counts."""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from typing import Optional

import requests

from .config import MunicipalitiesConfig
from .mapper import Triple
from .serializer import parse_ntriples


class GeometryLookupError(Exception):
    """The live geometry year query returned an unreadable body."""


class LindasClient:
    def __init__(self, config: MunicipalitiesConfig, session: requests.Session | None = None):
        self.config = config
        self.session = session or requests.Session()

    @property
    def _verify(self) -> bool:
        return not self.config.debug_local_test

    def _query(self, sparql: str, accept: str):
        response = self.session.post(
            self.config.lindas_query_url,
            data={"query": sparql},
            headers={
                "Accept": accept,
                "Accept-Encoding": "identity",
                "User-Agent": self.config.user_agent,
            },
            timeout=600,
            verify=self._verify,
        )
        response.raise_for_status()
        return response

    def fetch_graph(self) -> set[Triple]:
        graph = self.config.target_graph
        response = self._query(
            f"CONSTRUCT {{ ?s ?p ?o }} WHERE {{ GRAPH <{graph}> {{ ?s ?p ?o }} }}",
            "application/n-triples",
        )
        triples = parse_ntriples(response.content.decode("utf-8"))
        if not triples and self.count_triples():
            # An empty body must not pass for an empty graph: it would skip the removal guard.
            raise RuntimeError("Live graph fetch returned no triples but the graph is not empty")
        return triples

    def count_triples(self) -> int:
        graph = self.config.target_graph
        response = self._query(
            f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH <{graph}> {{ ?s ?p ?o }} }}",
            "application/sparql-results+json",
        )
        return int(response.json()["results"]["bindings"][0]["n"]["value"])

    def fetch_geometry_year(self, subject_iri: str) -> Optional[int]:
        graph = self.config.target_graph
        response = self._query(
            f"SELECT ?g WHERE {{ GRAPH <{graph}> {{ <{subject_iri}> "
            f"<http://www.opengis.net/ont/geosparql#hasGeometry> ?g }} }}",
            "application/sparql-results+json",
        )
        try:
            bindings = response.json()["results"]["bindings"]
        except (ValueError, KeyError, TypeError) as exc:
            raise GeometryLookupError(f"unreadable SPARQL result: {exc!r}") from exc
        years = []
        for binding in bindings:
            try:
                match = re.search(r":(\d{4})$", binding["g"]["value"])
            except (KeyError, TypeError):
                continue
            if match:
                years.append(int(match.group(1)))
        return max(years) if years else None

    def fetch_version_geometries(self) -> dict[str, str]:
        """Return the live historyMunicipalityId -> version geometry links."""
        prefix = "https://ld.admin.ch/municipality/version/"
        response = self._query(
            f"SELECT ?v ?g WHERE {{ GRAPH <{self.config.target_graph}> {{ "
            f"?v <http://www.opengis.net/ont/geosparql#hasGeometry> ?g "
            f'FILTER(STRSTARTS(STR(?v), "{prefix}")) }} }}',
            "application/sparql-results+json",
        )
        try:
            return {
                b["v"]["value"].removeprefix(prefix): b["g"]["value"]
                for b in response.json()["results"]["bindings"]
            }
        except (ValueError, KeyError, TypeError) as exc:
            raise GeometryLookupError(f"unreadable SPARQL result: {exc!r}") from exc

    def replace_graph(self, nt_path: Path) -> None:
        url = self.config.lindas_update_url
        if not url or "graphdb" not in url:
            raise ValueError("LINDAS_UPDATE_URL must be a GraphDB statements endpoint")
        auth = (self.config.user, self.config.password or "") if self.config.user else None
        with open(nt_path, "rb") as handle:
            response = self.session.put(
                url,
                params={"context": f"<{self.config.target_graph}>"},
                data=handle,
                headers={
                    "Content-Type": "application/n-triples",
                    "User-Agent": self.config.user_agent,
                },
                auth=auth,
                timeout=600,
                verify=self._verify,
            )
        if not 200 <= response.status_code < 300:
            raise RuntimeError(
                f"Graph replace failed: HTTP {response.status_code}: {response.text[:500]}"
            )

    def verify_count(
        self, expected: int, attempts: int = 5, delay_s: float = 30.0, sleep=time.sleep
    ) -> None:
        actual: int | None = None
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                actual = self.count_triples()
                last_error = None
                if actual == expected:
                    return
            except (requests.RequestException, ValueError, KeyError, IndexError) as error:
                last_error = error
            if attempt < attempts - 1:
                sleep(delay_s)
        detail = f"last error: {last_error}" if last_error else f"got {actual}"
        raise RuntimeError(
            f"Triple count mismatch after {attempts} attempts: expected {expected}, {detail}"
        )


def publish(
    config: MunicipalitiesConfig,
    nt_path: Path,
    session: requests.Session | None = None,
    sleep=time.sleep,
) -> int:
    # write_ntriples emits exactly one line per triple; str.splitlines would
    # also split on U+2028 and similar characters left raw in literals.
    expected = Path(nt_path).read_bytes().count(b"\n")
    client = LindasClient(config, session)
    client.replace_graph(nt_path)
    client.verify_count(expected, sleep=sleep)
    return expected


if __name__ == "__main__":
    count = publish(MunicipalitiesConfig.from_env(), Path(sys.argv[1]))
    print(f"PUBLISHED_TRIPLES={count}")
