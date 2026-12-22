# municipalities2lindas: eCH-0071 v1.2.0

**Done:** v1.2.0 is the source and this pipeline is the PROD writer. This file
keeps what the switch from v1.1 changed in the data, and what is still open.

The parser accepts `1.1` (namespace `http://www.ech.ch/xmlns/eCH-0071/1`) and
`1.2.0` (`.../eCH-0071/2`). `source.select_member` takes the zip folder equal to
the version or starting with `<version> `.

## Where the version is set

`municipalities_reusable_workflow.yml` sets `ECH0071_VERSION: "1.2.0"` at
workflow level, and the `config.py` default is `1.2.0` as well. The 2027-01-01
BFS zip contains no `1.1` folder, so `1.1` now fails source selection.

Rolling back to v1.1 or to a zip older than 2027-01-01 is not supported.
`shapes/versions.ttl` matches the 2027 data: it closes
`district/changeevent/157` without `vl:predecessor`, and the 2026 files (v1.1
and v1.2.0) give that event six predecessors, so their build fails SHACL.

## Known difference v1.1 → v1.2.0 (both files valid from 2026-01-01)

Measured on the 2026-01-01 files; re-measure on the file you actually use.

- v1.2.0 data starts in 1848 (v1.1: 1960).
- All existing canton, district-version and municipality-version ids are kept.
- 468 municipality versions are added (1848-1959).
- 3,145 municipality and 197 district admission dates change; 25 canton dates
  change.
- 337 municipality versions change admission number and mode. This **renames
  change-event IRIs**: the synthetic 1960 initial recordings
  `…/changeevent/{n}_{histId}` (admission mode 20) become real events
  `…/changeevent/{n}`. Consumers referencing those event IRIs are affected.

## Pre-1960 municipalities share `municipalityId` 7700

In v1.2.0, all 468 municipality versions of municipalities that existed only
before 1960 carry `municipalityId` 7700 (confirmed by BFS as intended, not a
placeholder; no correction planned; BFS says to key on `historyMunicipalityId`).
Present since at least the 2026-01-01 delivery. Left alone, `…/municipality/7700`
would merge ~470 unrelated municipalities and fail SHACL (`schema:name`,
`vl:version` max count).

`source._disambiguate_pre_1960` rewrites those records to
`7700{historyMunicipalityId}` (e.g. `770016136`) at parse time, so identity
IRIs, register IRIs and `vl:identityIdentifier` use the synthetic number. The
register literals `ech:municipalityId` and `schema:identifier` keep the BFS
value 7700 (stored as `bfsMunicipalityId` on the record), because the register
mirrors BFS. A 7700 record without `historyMunicipalityId` is skipped with a
warning. The synthetic numbers are 9 digits; real numbers stop at 9760, so they
cannot collide.

Each such identity has exactly one version, and every version gets a deprecated
identity whatever its abolition mode (in the 2027 file: 185 × 29, 151 × 26,
132 × 23). Real ids keep the legacy rule, where only the last mode-29 version
makes a deprecated identity; applied per version, that rule would skip the 23/26
ones and leave nameless `schema:inDefinedTermSet` stubs from inference. The
other identity filters (entry mode 11/12/13, resolvable `districtHistId`,
abolition number, short name) still apply; a 7700 version that fails one is
logged as a warning (none in the 2027 file). The
abolition number of a 23/26 version matches its successor's admission number
(often a real BFS id), but versions are not chained to one identity across 7700
and real ids. These identities have no swisstopo `prov:hadPrimarySource`:
swisstopo has no boundary resource for the synthetic numbers.

The numbers are ours, not BFS's. BFS declined to reserve real numbers (the
cantonal number ranges have no room and renumbering is out of the question), so
this derivation is permanent.

## Keep in mind

- Quirks B1-B8 still apply. Do not fix one together with a source version change;
  each fix alters IRIs that consumers reference (see
  [municipalities2lindas-triple-contract.md](municipalities2lindas-triple-contract.md)).
- The geometry years are not derived from the source data; see
  [municipalities2lindas-geometry-years.md](municipalities2lindas-geometry-years.md).
- `MIN_COUNTS` in `source.py` (26 / 300 / 5000) were set for v1.1. Keep the
  bounds a plausibility floor, not a mirror of the data.

## Open

- There is no v1.2.0 test fixture or expected `.nt`; only the v1.1 ones exist.
