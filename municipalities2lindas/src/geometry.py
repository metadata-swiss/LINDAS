"""Detect the newest geometry year published on geo.ld.admin.ch."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import requests

from .config import MunicipalitiesConfig
from .lindas import GeometryLookupError, LindasClient

GEOMETRY_URL = "https://geo.ld.admin.ch/boundaries/{kind}/geometry-g1/{ref_id}:{year}"


class ProbeError(Exception):
    """The probe could not decide whether a year is published."""


class GeometryYearError(Exception):
    """Live lookup and probe both failed, so the configured year could regress the graph."""


def probe_newest_year(
    kind: str,
    ref_id: str,
    start_year: int,
    floor: int,
    *,
    session: requests.Session,
    verify: bool,
    user_agent: str,
    timeout: float = 10.0,
) -> Optional[int]:
    """Return the newest year in floor..start_year whose geometry IRI exists."""
    for year in range(start_year, floor - 1, -1):
        url = GEOMETRY_URL.format(kind=kind, ref_id=ref_id, year=year)
        try:
            response = session.head(
                url,
                headers={"User-Agent": user_agent},
                timeout=timeout,
                verify=verify,
                allow_redirects=True,
            )
        except requests.RequestException as exc:
            raise ProbeError(f"HEAD {url} failed: {exc}") from exc
        if response.status_code == 200:
            return year
        if response.status_code != 404:
            raise ProbeError(f"HEAD {url} returned {response.status_code}")
    return None


@dataclass(frozen=True)
class ResolvedYears:
    canton: str
    municipality: str
    details: dict
    log: list


# (level, geo.ld.admin.ch kind, reference id, subject IRI of the reference entity)
_LEVELS = (
    ("canton", "canton", "2", "https://ld.admin.ch/canton/2"),
    ("municipality", "municipality", "351", "https://ld.admin.ch/municipality/351"),
)


def _parse_year(env_name: str, value: str) -> int:
    if len(value) != 4 or not value.isdigit():
        raise ValueError(f"{env_name} must be a four-digit year, got {value!r}")
    return int(value)


def resolve_geometry_years(
    config: MunicipalitiesConfig,
    current_year: int,
    *,
    session: Optional[requests.Session] = None,
    client: Optional[LindasClient] = None,
) -> ResolvedYears:
    """Pick each level's year: probe, else live graph, else configured.

    Raises GeometryYearError when the live lookup and the probe both fail.
    """
    client = client or LindasClient(config)
    session = session or client.session
    configured_years = {
        "canton": _parse_year("CANTON_GEOMETRY_YEAR", config.canton_geometry_year),
        "municipality": _parse_year(
            "MUNICIPALITY_GEOMETRY_YEAR", config.municipality_geometry_year
        ),
    }
    years, details, log = {}, {}, []
    for level, kind, ref_id, subject in _LEVELS:
        configured = configured_years[level]
        lookup_error = None
        try:
            live = client.fetch_geometry_year(subject)
        except (requests.RequestException, GeometryLookupError) as exc:
            log.append(f"::warning::{level} live geometry year lookup failed: {exc}")
            live, lookup_error = None, exc
        fallback = live if live is not None else configured
        floor = max(configured, fallback)
        try:
            probed = probe_newest_year(
                kind,
                ref_id,
                current_year,
                floor,
                session=session,
                verify=not config.debug_local_test,
                user_agent=config.user_agent,
            )
        except ProbeError as exc:
            log.append(f"::warning::{level} geometry probe failed: {exc}")
            probed = None
        if probed is not None:
            year, source = probed, "probe"
        elif lookup_error is not None:
            raise GeometryYearError(
                f"{level}: live year lookup failed ({lookup_error}) and the probe "
                "found no year; refusing to fall back to the configured year"
            )
        else:
            year, source = fallback, "configured" if live is None else "live"
            log.append(f"::warning::{level} geometry year falls back to {source}: {year}")
        years[level] = str(year)
        details[level] = {
            "year": str(year),
            "source": source,
            "configured": str(configured),
            "live": None if live is None else str(live),
        }
        log.append(f"::notice::{level} geometry year {year} ({source})")
    return ResolvedYears(years["canton"], years["municipality"], details, log)
