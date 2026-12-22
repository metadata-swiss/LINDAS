"""Link municipality versions to swisstopo's generalised boundary geometries."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Optional, Set

import requests
from rdflib import URIRef
from rdflib.namespace import RDF

from .config import MunicipalitiesConfig
from .lindas import GeometryLookupError, LindasClient
from .mapper import GEO, LD, VL, Triple

SWISSTOPO_QUERY_URL = "https://geo.ld.admin.ch/query"
GEOMETRY_PREFIX = "https://geo.ld.admin.ch/boundaries/municipalityversion/geometry/"
VERSION_PREFIX = f"{LD}municipality/version/"
_GEOMETRY_IRI = re.compile(re.escape(GEOMETRY_PREFIX) + r"(\d+):(\d{4}-\d{2}-\d{2})$")

# Fewer results than this, or covering less of the live links, mean a partial answer.
MIN_PUBLISHED = 5000
MIN_SHARE_OF_LIVE = 0.95

_QUERY = """PREFIX geo: <http://www.opengis.net/ont/geosparql#>
SELECT ?g WHERE {
  ?version a <https://ld.admin.ch/ech/71/MunicipalityVersion> ; geo:hasGeometry ?g .
  ?g geo:asWKT ?wkt .
}"""


class VersionGeometryError(Exception):
    """The live links could not be read, so no set of links is safe to publish."""


@dataclass(frozen=True)
class VersionGeometries:
    links: Dict[str, str]  # historyMunicipalityId -> geometry IRI
    source: str  # "swisstopo" or "live"
    log: list


def fetch_published(config: MunicipalitiesConfig, session: requests.Session) -> Dict[str, str]:
    """Return swisstopo's latest geometry per municipality version."""
    response = session.post(
        SWISSTOPO_QUERY_URL,
        data={"query": _QUERY},
        headers={"Accept": "application/sparql-results+json", "User-Agent": config.user_agent},
        timeout=600,
        verify=not config.debug_local_test,
    )
    response.raise_for_status()
    try:
        iris = [binding["g"]["value"] for binding in response.json()["results"]["bindings"]]
    except (ValueError, KeyError, TypeError) as exc:
        raise GeometryLookupError(f"unreadable SPARQL result: {exc!r}") from exc
    links: Dict[str, str] = {}
    # Same prefix and id, so sorting orders each version's geometries by date.
    for match in filter(None, map(_GEOMETRY_IRI.match, sorted(iris))):
        links[match.group(1)] = match.group(0)
    return links


def resolve_version_geometries(
    config: MunicipalitiesConfig,
    versions: Set[str],
    *,
    client: Optional[LindasClient] = None,
    minimum: int = MIN_PUBLISHED,
) -> VersionGeometries:
    """Take swisstopo's links; live ones fill gaps and replace a missing or partial answer."""
    client = client or LindasClient(config)
    # Without the live links a partial swisstopo answer would drop links unnoticed.
    try:
        live = client.fetch_version_geometries()
    except (requests.RequestException, GeometryLookupError) as exc:
        raise VersionGeometryError(f"live version geometry lookup failed: {exc}") from exc
    # A version the source no longer has gets no link, so it must not be kept or counted.
    live = {key: link for key, link in live.items() if key in versions}
    try:
        published = fetch_published(config, client.session)
    except (requests.RequestException, GeometryLookupError) as exc:
        problem = f"swisstopo lookup failed: {exc}"
    else:
        covered = len(published.keys() & live.keys())
        if len(published) < minimum:
            problem = f"swisstopo returned only {len(published)} version geometries"
        elif covered < MIN_SHARE_OF_LIVE * len(live):
            problem = f"swisstopo covers only {covered} of {len(live)} live version geometries"
        else:
            kept = {key: live[key] for key in live.keys() - published.keys()}
            log = [f"::warning::swisstopo lacks {len(kept)} live links; keeping them"]
            return VersionGeometries({**published, **kept}, "swisstopo", log if kept else [])
    log = [f"::warning::{problem}; keeping {len(live)} live links"]
    return VersionGeometries(live, "live", log)


def generated_versions(triples: Set[Triple]) -> Set[str]:
    """historyMunicipalityId of every municipality version in the build."""
    return {
        subject[len(VERSION_PREFIX):]
        for subject, predicate, obj in triples
        if predicate == RDF.type and obj == VL.Version and subject.startswith(VERSION_PREFIX)
    }


def version_geometry_triples(versions: Set[str], links: Dict[str, str]) -> Set[Triple]:
    return {
        (URIRef(f"{VERSION_PREFIX}{version}"), GEO.hasGeometry, URIRef(links[version]))
        for version in versions & links.keys()
    }
