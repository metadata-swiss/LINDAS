# municipalities2lindas geometry years

What `CANTON_GEOMETRY_YEAR` and `MUNICIPALITY_GEOMETRY_YEAR` do, when to change
them, and how they moved in the legacy pipeline. Read before changing either
value or the `geo:hasGeometry` mapping. Quirk B7 in
[municipalities2lindas-triple-contract.md](municipalities2lindas-triple-contract.md).

## Meaning

Each canton identity and each current municipality identity gets one
`geo:hasGeometry` link (deprecated municipalities get none) into the boundary
dataset on `geo.ld.admin.ch`, which
holds one geometry per boundary and year:

- canton: `https://geo.ld.admin.ch/boundaries/canton/geometry-g1/{cantonId}:{year}`
- municipality: `https://geo.ld.admin.ch/boundaries/municipality/geometry-g1/{municipalityId}:{year}`

The years are plain config (both default to 2026), not derived from the
source data, unless `GEOMETRY_YEAR_AUTODETECT` is on (see below). Normally the
pipeline does not check that the target IRIs exist; with the flag on it
probes only two reference IRIs (canton Bern, city of Bern), not every emitted
one. A spot
check (2026-11) resolved canton 1 for 2023/2024 and municipality 261 for
2025/2026; a year that does not exist returns 404. Not checked: every emitted
id, in particular abolished municipalities against a recent year.

A municipality whose number first appears after 1 January of the geometry year
gets no link: that year's boundary set cannot contain it (e.g. Clairval, 718,
new on 2027-01-01, returned 404 for 2025-2027 on 2026-12-22). The link appears
once the year moves on. A merger that keeps an existing number still links, to
the boundary as of the geometry year.

## When and who

The reusable workflow passes both years and the auto-detection flag from repo
variables of the same name; unset variables keep the `config.py` defaults. The
variables are repo-wide, so a change applies to TEST, INT and PROD at once.
Nothing changes the year automatically unless the opt-in flag is on (see
below). The pipeline owners decide, with the consumers of
these IRIs. Change a year when:

- `geo.ld.admin.ch` publishes a newer boundary set and the register should link
  to it (municipalities change with mergers, roughly every one or two years).
- Moving to eCH-0071 v1.2.0 (step 2), where the years must be decided
  deliberately.
- Emitted geometry IRIs start returning 404.

Rules:

- A change rewrites every `geo:hasGeometry` triple. Roll it out on TEST/INT
  first and review the diff.
- Keep it out of the v1.2.0 switch commit, like any other quirk fix.
- Until step 2 the legacy pipeline is the PROD writer. Changing a year only in
  this port makes the two writers disagree.
- Canton and municipality years are independent. Check both whenever one moves.

## Auto-detection (opt-in)

`GEOMETRY_YEAR_AUTODETECT` (default `false`) makes `build` choose the years
itself. Implemented in `municipalities2lindas/src/geometry.py`, called from
`main.py`. The reusable workflow passes it, and both years, from repo variables of the same name; unset variables keep the defaults.

- Probe: HEAD requests on canton Bern (id 2) and the city of Bern (id 351) at
  the geometry IRIs, from the current UTC year downward. The newest hit is the
  year for that level. Canton and municipality are resolved independently.
- Live year: the year suffix of the `hasGeometry` object of
  `https://ld.admin.ch/canton/2` and `.../municipality/351` in `TARGET_GRAPH`,
  read through `LINDAS_QUERY_URL`.
- Floor: the probe stops at max(configured year, live year). The floor limits
  the probe only.
- Failure chain: if the probe fails or finds nothing, the live year wins, even
  below the configured year, because an outage must never change the graph.
  The configured year is used only when the live graph has no geometry link
  for the reference entity (e.g. an empty graph on initial import). If the
  live lookup fails (request error or unreadable result) and the probe finds
  nothing, the build fails (`ERROR: cannot determine geometry year`) rather
  than risk moving the graph back to an older configured year.
- Logging: every level whose year does not come from the probe logs a
  `::warning::`; a failed live-year lookup logs its own warning, even if the
  probe then succeeds. Chosen years are logged as `::notice::` and written to
  `source_info.json` under `geometry_years` (per level: year, source
  `probe|live|configured`, configured, live). `live` is null when the live
  year is unknown.
- Validation: with the flag on, a `CANTON_GEOMETRY_YEAR` or
  `MUNICIPALITY_GEOMETRY_YEAR` that is not exactly four digits fails the build
  (`ERROR: invalid geometry year configuration`, exit 1). With the flag off the
  variables are used unvalidated, as before.
- Role of the configured years: defaults and pin with the flag off; probe
  floor and last-resort fallback with it on.
- Rollback: switch the flag off and set the year by hand.

Not covered:

- Districts: the mapper emits no district geometry links.
- The 41 municipality ids 9xxx (BFS special areas such as lakes; an inference)
  have no geometry in any year 2020-2026 and stay dangling links, as in the
  live graph today.
- A year change still rewrites every `geo:hasGeometry` triple, so the rules
  above apply: TEST/INT first, review the diff, and the legacy pipeline stays
  the PROD writer until step 2.

## Version geometries

Each `municipality/version/{historyMunicipalityId}` gets one `geo:hasGeometry`
link to
`https://geo.ld.admin.ch/boundaries/municipalityversion/geometry/{historyMunicipalityId}:{date}`
(#1156). swisstopo publishes these from the BFS time series since 1850. No year
setting applies: `build` asks the geo.ld.admin.ch SPARQL endpoint which
geometries exist and takes the latest date per version. The date cannot be
derived from BFS data. Code: `municipalities2lindas/src/version_geometry.py`.

- A version swisstopo has no geometry for gets no link. A local build on
  2026-12-22 (source valid from 2027-01-01) linked 6315 versions and missed 29:
  17 lasting one day, 8 starting in 2027, 4 ending in 1849.
- Live links of versions no longer in the source are ignored: they are neither
  kept nor counted.
- A version with a live link that is missing from swisstopo's answer keeps that
  link, and a `::warning::` counts them.
- If the lookup fails, returns fewer than 5000 geometries, or covers fewer than
  95% of the versions that have a live link, the live links are kept and a
  `::warning::` is logged.
- If the live links cannot be read, the build fails, whatever swisstopo
  answered: a partial answer could not be detected. An empty graph is not a
  failure.
- Links are therefore never removed because swisstopo stops answering for a
  version; a deliberate withdrawal needs a manual removal from the graph.
- `source_info.json` reports `version_geometries` (source, linked, missing).

## History in the legacy pipeline

The legacy GitLab `main-graphdb` pipeline is the source of the defaults.

Municipality year, set in the BIND of the Identity-Municipality SPARQL
CONSTRUCT:

| Date | Commit | Author | Change |
| --- | --- | --- | --- |
| 2023-08-22 | 5595505 | Adrian Gschwend | Introduced at 2023 |
| 2025-06-10 | 29e8dfc | Michael Luggen | 2023 to 2025 |
| 2025-06-16 | 3b9024f | Michael Luggen | 2025 to 2024, because the 2025 geometries were not ready |
| 2026-03-10 | 8173fb7 | Benedikt Hitz | 2024 to 2026 |

The year stayed at 2023 for almost two years, and 2026 skips 2025. A
commented-out `:2022` municipality line in the XRM mapping was never active.

Canton year, set in the XRM mapping and the CARML file generated from it:

| Date | Commit | Author | Change |
| --- | --- | --- | --- |
| 2022-12-07 | 254b661 | Michael Luggen | Introduced at 2022 (first register version) |
| 2023-08-22 | 5595505 | Adrian Gschwend | 2022 to 2023, same commit that added the municipality geo links |
| 2026-12-22 | #1156 | Thomas Meyhack | 2023 to 2026, in this port only |

The legacy canton year never moved past 2023. It lives in a different file than
the municipality year, so the later municipality bumps (SPARQL only) may simply
have missed it. This port moved to 2026 because Moutier changed from Bern to
Jura on 2026-01-01, which the 2023 canton shapes do not show.
