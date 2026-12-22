import logging
import unittest
from pathlib import Path

import rdflib
from rdflib import XSD, Literal, URIRef
from rdflib.namespace import RDF

from municipalities2lindas.tests.helpers import make_test_config
from municipalities2lindas.src.mapper import (
    CHE,
    ECH,
    CH,
    GEO,
    GN,
    PROV,
    REG,
    SCHEMA,
    SKOS,
    VL,
    Nomenclature,
    MUTATION_REASON,
    build_graph,
    description_triples,
    event_triples,
    identity_triples,
    inferred_triples,
    mutation_reason_vocab_triples,
    lit_date,
    lit_int,
    lit_str,
    register_and_version_triples,
)
from municipalities2lindas.src.source import PRE_1960_MUNICIPALITY_ID, parse_nomenclature

FIXTURE = Path(__file__).parent / "fixtures" / "ech0071_v1_1_sample.xml"
LD = "https://ld.admin.ch/"
AGVCH = "https://register.ld.admin.ch/agvch/"

# the synthetic fixture has events no description rule fits
logging.getLogger("municipalities2lindas.src.mapper").setLevel(logging.ERROR)


def t(s, p, o):
    return (URIRef(s), URIRef(p), o if isinstance(o, Literal) else URIRef(o))


class RegisterAndVersionTriplesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = make_test_config()
        n = parse_nomenclature(FIXTURE.read_bytes(), config.expected_namespace)
        cls.triples = register_and_version_triples(n, config)

    def objects(self, s, p):
        return {o for (s2, p2, o) in self.triples if s2 == URIRef(s) and p2 == URIRef(p)}

    def test_canton_identity(self):
        canton = LD + "canton/1"
        types = self.objects(canton, str(RDF.type))
        self.assertEqual(
            types,
            {
                URIRef("https://schema.ld.admin.ch/Canton"),
                URIRef("http://schema.org/AdministrativeArea"),
                URIRef("http://schema.org/State"),
                URIRef("http://schema.org/DefinedTerm"),
                URIRef("https://version.link/Identity"),
            },
        )
        self.assertIn(
            t(
                canton,
                "http://www.opengis.net/ont/geosparql#hasGeometry",
                "https://geo.ld.admin.ch/boundaries/canton/geometry-g1/1:2023",
            ),
            self.triples,
        )
        self.assertIn(
            t(canton, "http://schema.org/validFrom", Literal("1960-01-01", datatype=XSD.date, normalize=False)),
            self.triples,
        )
        self.assertEqual(
            self.objects(canton, "http://www.w3.org/ns/prov#hadPrimarySource"),
            {
                URIRef("https://geo.ld.admin.ch/boundaries/canton/1"),
                URIRef(AGVCH + "canton/1"),
            },
        )
        self.assertIn(
            t(canton, "http://www.w3.org/2004/02/skos/core#hiddenLabel", lit_str("Zürich")),
            self.triples,
        )
        self.assertEqual(self.objects(canton, "http://schema.org/name"), set())
        self.assertIn(t(str(CHE), "http://schema.org/containsPlace", canton), self.triples)

    def test_district_version(self):
        v = LD + "district/version/10104"
        self.assertEqual(self.objects(v, "http://schema.org/isPartOf"), {URIRef(LD + "canton/2")})
        self.assertEqual(
            self.objects(v, "http://schema.org/containedInPlace"), {URIRef(LD + "canton/2")}
        )
        self.assertEqual(self.objects(v, "https://version.link/identity"), {URIRef(LD + "district/201")})
        self.assertEqual(self.objects(v, "https://version.link/identityIdentifier"), {lit_int("201")})
        self.assertEqual(self.objects(v, "http://schema.org/validThrough"), set())

    def test_municipality_version_points_to_district_version(self):
        self.assertEqual(
            self.objects(LD + "municipality/version/11006", "http://schema.org/isPartOf"),
            {URIRef(LD + "district/version/10104")},
        )

    def test_register_district_multi_entry_mode(self):
        p = str(ECH.districtEntryModeId)
        self.assertEqual(self.objects(AGVCH + "district/101", p), {lit_int("15")})
        self.assertEqual(self.objects(AGVCH + "district/201", p), {lit_int("16")})

    def test_register_municipality_version_fields(self):
        v = AGVCH + "municipalityversion/11005"
        self.assertEqual(
            self.objects(v, str(ECH.municipalityAbolitionModeId)), {lit_int("24")}
        )
        self.assertEqual(self.objects(v, str(ECH.cantonAbbreviation)), {lit_str("ZH")})
        self.assertEqual(
            self.objects(v, str(ECH.municipality)), {URIRef(AGVCH + "municipality/3")}
        )
        preds = {p for (s, p, o) in self.triples if s == URIRef(v)}
        self.assertFalse([p for p in preds if str(p).startswith(str(ECH) + "districtEntryMode")])

    def test_pre_1960_register_keeps_bfs_municipality_id(self):
        xml = (
            f'<eCH-0071:nomenclature xmlns:eCH-0071="http://www.ech.ch/xmlns/eCH-0071/2">'
            "<validFrom>2026-01-01</validFrom><cantons/><districts/><municipalities>"
            "<municipality><historyMunicipalityId>16136</historyMunicipalityId>"
            f"<municipalityId>{PRE_1960_MUNICIPALITY_ID}</municipalityId></municipality>"
            "</municipalities></eCH-0071:nomenclature>"
        ).encode()
        config = make_test_config(ech0071_version="1.2.0")
        triples = register_and_version_triples(
            parse_nomenclature(xml, config.expected_namespace), config
        )

        def objects(s, p):
            return {o for (s2, p2, o) in triples if s2 == URIRef(s) and p2 == p}

        bfs_id = {lit_int(PRE_1960_MUNICIPALITY_ID)}
        version = AGVCH + "municipalityversion/16136"
        register = AGVCH + "municipality/770016136"
        self.assertEqual(objects(version, ECH.municipalityId), bfs_id)
        self.assertEqual(objects(version, ECH.municipality), {URIRef(register)})
        self.assertEqual(objects(register, ECH.municipalityId), bfs_id)
        self.assertEqual(objects(register, SCHEMA.identifier), bfs_id)
        self.assertEqual(
            objects(LD + "municipality/version/16136", VL.identityIdentifier),
            {lit_int("770016136")},
        )

    def test_b1_district_event_on_municipality_iri(self):
        e = LD + "municipality/changeevent/157"
        self.assertEqual(
            self.objects(e, str(RDF.type)),
            {ECH.DistrictChangeEvent, ECH.MunicipalityChangeEvent},
        )
        self.assertIn(lit_int("157"), self.objects(e, str(ECH.districtAdmissionNumber)))
        self.assertIn(lit_int("157"), self.objects(e, str(ECH.municipalityAdmissionNumber)))
        self.assertFalse(
            [s for (s, p, o) in self.triples if str(s).startswith(LD + "district/changeevent/")]
        )

    def test_literals_not_normalised(self):
        config = make_test_config()
        n = Nomenclature(
            valid_from="2026-01-01",
            cantons=[{"cantonId": "01", "cantonAbbreviation": "ZH"}],
            districts=[],
            municipalities=[],
        )
        triples = register_and_version_triples(n, config)
        ids = {o for (s, p, o) in triples if p == SCHEMA.identifier}
        self.assertIn(lit_int("01"), ids)
        self.assertEqual({str(o) for o in ids}, {"01"})


class IdentityTriplesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = make_test_config()
        n = parse_nomenclature(FIXTURE.read_bytes(), config.expected_namespace)
        cls.triples = identity_triples(n, config)

    def objects(self, s, p):
        return {o for (s2, p2, o) in self.triples if s2 == URIRef(s) and p2 == URIRef(p)}

    def uris(self, *values):
        return {URIRef(v) for v in values}

    def test_current_municipality_identity(self):
        s = LD + "municipality/1"
        self.assertEqual(
            self.objects(s, RDF.type),
            {VL.Identity, CH.PoliticalMunicipality, SCHEMA.DefinedTerm},
        )
        self.assertEqual(self.objects(s, VL.version), self.uris(LD + "municipality/version/11003"))
        self.assertEqual(self.objects(s, SCHEMA.name), {lit_str("Aach-Bbach")})
        self.assertEqual(self.objects(s, SCHEMA.identifier), {lit_int("1")})
        self.assertEqual(self.objects(s, SCHEMA.isPartOf), self.uris(LD + "district/101"))
        self.assertEqual(
            self.objects(s, GEO.hasGeometry),
            self.uris("https://geo.ld.admin.ch/boundaries/municipality/geometry-g1/1:2026"),
        )
        self.assertEqual(
            self.objects(s, PROV.hadPrimarySource),
            self.uris(
                AGVCH + "municipalityversion/11003",
                "https://geo.ld.admin.ch/boundaries/municipality/1",
            ),
        )
        self.assertEqual(self.objects(s, GN.featureCode), {GN["A.ADM3"]})
        self.assertEqual(
            self.objects(s, SCHEMA.inDefinedTermSet), self.uris(LD + "dimension/municipality")
        )
        self.assertEqual(
            self.objects(s, VL.inVersionedIdentitySet), self.uris(LD + "fso/register")
        )

    def test_entry_mode_types(self):
        s3 = LD + "municipality/3"
        self.assertIn(CH.MunicipalityFreeArea, self.objects(s3, RDF.type))
        self.assertEqual(self.objects(s3, SCHEMA.isPartOf), self.uris(LD + "district/201"))
        self.assertIn(CH.CantonalLakePortion, self.objects(LD + "municipality/4", RDF.type))

    def test_deprecated_municipality(self):
        s = LD + "municipality/4"
        self.assertIn(VL.Deprecated, self.objects(s, RDF.type))
        self.assertEqual(self.objects(s, VL.version), self.uris(LD + "municipality/version/11007"))
        self.assertEqual(self.objects(s, SCHEMA.isPartOf), self.uris(LD + "district/102"))
        self.assertNotIn(SCHEMA.DefinedTerm, self.objects(s, RDF.type))
        for p in (GN.featureCode, SCHEMA.inDefinedTermSet, GEO.hasGeometry):
            self.assertEqual(self.objects(s, p), set())

    def test_b4_tie_gives_two_versions(self):
        s = LD + "municipality/5"
        self.assertEqual(
            self.objects(s, VL.version),
            self.uris(LD + "municipality/version/11008", LD + "municipality/version/11009"),
        )
        self.assertEqual(self.objects(s, SCHEMA.name), {lit_str("Edorf"), lit_str("Edorf-Neu")})

    def test_b3_non29_abolished_has_no_identity(self):
        subjects = {s for (s, _, _) in self.triples}
        self.assertNotIn(URIRef(LD + "municipality/2"), subjects)
        self.assertNotIn(URIRef(LD + "municipality/6"), subjects)

    def test_current_district_identity(self):
        s = LD + "district/201"
        self.assertEqual(
            self.objects(s, RDF.type), {VL.Identity, CH.District, SCHEMA.DefinedTerm}
        )
        self.assertEqual(self.objects(s, VL.version), self.uris(LD + "district/version/10104"))
        self.assertEqual(self.objects(s, SCHEMA.name), {lit_str("Gamma")})
        self.assertEqual(self.objects(s, SCHEMA.isPartOf), self.uris(LD + "canton/2"))
        self.assertEqual(
            self.objects(s, SCHEMA.inDefinedTermSet), self.uris(LD + "dimension/district")
        )
        self.assertEqual(
            self.objects(s, PROV.hadPrimarySource), self.uris(AGVCH + "districtversion/10104")
        )

    def test_b2_district_current_and_deprecated(self):
        s = LD + "district/101"
        self.assertIn(VL.Deprecated, self.objects(s, RDF.type))
        self.assertEqual(
            self.objects(s, VL.version),
            self.uris(LD + "district/version/10100", LD + "district/version/10101"),
        )
        self.assertEqual(self.objects(s, SCHEMA.name), {lit_str("Alt-Alpha"), lit_str("Alpha")})

    def test_deprecated_district_without_current(self):
        s = LD + "district/102"
        self.assertIn(VL.Deprecated, self.objects(s, RDF.type))
        self.assertEqual(self.objects(s, VL.version), self.uris(LD + "district/version/10102"))


class IdentityEdgeCasesTest(unittest.TestCase):
    DISTRICT = {"districtHistId": "1", "districtId": "10", "cantonId": "1"}

    def identity(self, *municipalities, mid="7"):
        n = Nomenclature("2026-01-01", [], [self.DISTRICT], list(municipalities))
        triples = identity_triples(n, make_test_config())
        return {(p, o) for (s, p, o) in triples if s == URIRef(LD + "municipality/" + mid)}

    @staticmethod
    def muni(hist, **over):
        rec = {
            "historyMunicipalityId": hist,
            "municipalityId": "7",
            "districtHistId": "1",
            "municipalityShortName": "X",
            "municipalityEntryMode": "11",
            "municipalityAdmissionDate": "2000-01-01",
        }
        rec.update(over)
        return rec

    def geometry(self, *municipalities):
        return {o for (p, o) in self.identity(*municipalities) if p == GEO.hasGeometry}

    def test_number_new_after_the_geometry_year_has_no_geometry(self):
        rec = self.muni("2", municipalityAdmissionDate="2027-01-01")
        self.assertEqual(self.geometry(rec), set())
        self.assertIn((RDF.type, SCHEMA.DefinedTerm), self.identity(rec))

    def test_number_new_on_the_geometry_years_first_day_has_geometry(self):
        rec = self.muni("2", municipalityAdmissionDate="2026-01-01")
        self.assertEqual(len(self.geometry(rec)), 1)

    def test_new_version_of_an_existing_number_keeps_geometry(self):
        old = self.muni(
            "1",
            municipalityAbolitionNumber="5",
            municipalityAbolitionMode="26",
            municipalityAbolitionDate="2026-12-31",
        )
        new = self.muni("2", municipalityAdmissionDate="2027-01-01")
        self.assertEqual(len(self.geometry(old, new)), 1)

    def test_new_number_changed_again_still_has_no_geometry(self):
        first = self.muni(
            "1",
            municipalityAdmissionDate="2027-01-01",
            municipalityAbolitionNumber="5",
            municipalityAbolitionMode="24",
            municipalityAbolitionDate="2027-05-31",
        )
        second = self.muni("2", municipalityAdmissionDate="2027-06-01")
        self.assertEqual(self.geometry(first, second), set())

    def test_abolished_with_current_version_is_not_deprecated(self):
        old = self.muni(
            "1",
            municipalityAbolitionNumber="5",
            municipalityAbolitionMode="29",
            municipalityAbolitionDate="2010-01-01",
        )
        got = self.identity(old, self.muni("2"))
        self.assertNotIn((RDF.type, VL.Deprecated), got)
        self.assertEqual(
            {o for (p, o) in got if p == VL.version},
            {URIRef(LD + "municipality/version/2")},
        )
        self.assertIn((RDF.type, SCHEMA.DefinedTerm), got)

    def test_missing_admission_date_gives_no_identity(self):
        rec = self.muni("1")
        del rec["municipalityAdmissionDate"]
        self.assertEqual(self.identity(rec), set())

    def test_unresolved_district_gives_no_identity(self):
        self.assertEqual(self.identity(self.muni("1", districtHistId="99")), set())

    def test_entry_mode_outside_11_12_13_gives_no_identity(self):
        self.assertEqual(self.identity(self.muni("1", municipalityEntryMode="14")), set())

    @classmethod
    def pre_1960(cls, abolition_mode):
        return cls.muni(
            "16136",
            municipalityId="770016136",
            bfsMunicipalityId=PRE_1960_MUNICIPALITY_ID,
            municipalityAbolitionNumber="5",
            municipalityAbolitionMode=abolition_mode,
            municipalityAbolitionDate="1850-12-31",
        )

    def test_pre_1960_identity_has_no_swisstopo_source(self):
        got = self.identity(self.pre_1960("29"), mid="770016136")
        self.assertIn((RDF.type, VL.Deprecated), got)
        self.assertEqual(
            {o for (p, o) in got if p == PROV.hadPrimarySource},
            {URIRef(AGVCH + "municipalityversion/16136")},
        )

    def test_current_pre_1960_identity_has_no_swisstopo_geometry(self):
        rec = self.muni("16136", municipalityId="770016136", bfsMunicipalityId=PRE_1960_MUNICIPALITY_ID)
        got = self.identity(rec, mid="770016136")
        self.assertIn((RDF.type, SCHEMA.DefinedTerm), got)
        self.assertEqual({o for (p, o) in got if p == GEO.hasGeometry}, set())

    def test_pre_1960_version_renamed_or_moved_gets_deprecated_identity(self):
        for mode in ("23", "26"):
            with self.subTest(abolition_mode=mode):
                got = self.identity(self.pre_1960(mode), mid="770016136")
                self.assertIn((RDF.type, VL.Identity), got)
                self.assertIn((RDF.type, VL.Deprecated), got)
                self.assertIn((SCHEMA.name, lit_str("X")), got)
                self.assertIn((VL.version, URIRef(LD + "municipality/version/16136")), got)

    def test_pre_1960_version_without_identity_logs_warning(self):
        rec = self.pre_1960("23")
        rec["municipalityEntryMode"] = "14"
        with self.assertLogs("municipalities2lindas.src.mapper", "WARNING") as logs:
            got = self.identity(rec, mid="770016136")
        self.assertEqual(got, set())
        self.assertTrue(any("770016136" in line for line in logs.output))
        self.assertTrue(logs.records[0].getMessage().startswith("::warning::"))

    def test_pre_1960_version_with_identity_logs_nothing(self):
        with self.assertNoLogs("municipalities2lindas.src.mapper", "WARNING"):
            self.identity(self.pre_1960("23"), mid="770016136")

    def test_current_pre_1960_identity_logs_nothing(self):
        rec = self.muni("16136", municipalityId="770016136", bfsMunicipalityId=PRE_1960_MUNICIPALITY_ID)
        with self.assertNoLogs("municipalities2lindas.src.mapper", "WARNING"):
            self.identity(rec, mid="770016136")

    def test_real_id_abolished_without_mode_29_gives_no_identity(self):
        rec = self.muni(
            "1",
            municipalityAbolitionNumber="5",
            municipalityAbolitionMode="26",
            municipalityAbolitionDate="2010-01-01",
        )
        self.assertEqual(self.identity(rec), set())


class EventTriplesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = make_test_config()
        n = parse_nomenclature(FIXTURE.read_bytes(), config.expected_namespace)
        cls.triples = event_triples(n)

    def has(self, s, p, o):
        self.assertIn(t(s, p, o), self.triples)

    def about(self, s):
        return {x for x in self.triples if x[0] == URIRef(s)}

    def objects(self, s, p):
        return {x[2] for x in self.triples if x[0] == URIRef(s) and x[1] == URIRef(p)}

    def test_merger_event(self):
        e = LD + "municipality/changeevent/2001"
        v = LD + "municipality/version/"
        self.has(e, RDF.type, VL.ChangeEvent)
        self.has(e, RDF.type, CH.MunicipalityChangeEvent)
        self.has(e, SCHEMA.validFrom, Literal("2005-01-01", datatype=XSD.date))
        self.assertEqual(self.objects(e, VL.successor), {URIRef(v + "11003")})
        self.assertEqual(
            self.objects(e, VL.predecessor), {URIRef(v + "11001"), URIRef(v + "11002")}
        )
        self.has(e, VL.inVersionedIdentitySet, REG)
        self.has(v + "11001", VL.endEvent, e)
        self.has(v + "11003", VL.startEvent, e)

    def test_mutation_reasons_on_events(self):
        mr = ECH["mutationreason/"]
        # territorial change: mode 26 on both the abolished and admitted side
        self.assertEqual(
            self.objects(LD + "municipality/changeevent/2001", MUTATION_REASON),
            {URIRef(str(mr) + "26")},
        )
        # fusion: abolition mode 29 and admission mode 21 meet on one event
        self.assertEqual(
            self.objects(LD + "municipality/changeevent/2005", MUTATION_REASON),
            {URIRef(str(mr) + "29")},
        )
        self.assertEqual(
            self.objects(LD + "municipality/changeevent/2002", MUTATION_REASON),
            {URIRef(str(mr) + "23")},
        )
        self.assertEqual(
            self.objects(LD + "municipality/changeevent/1000_11001", MUTATION_REASON),
            {URIRef(str(mr) + "20")},
        )

    def test_no_reason_without_event(self):
        # legacy-parity: B6 - admission mode 25 mints no event, so no reason either
        self.assertEqual(self.about(LD + "municipality/changeevent/2004"), set())

    def test_every_reason_is_labelled_in_four_languages(self):
        triples = mutation_reason_vocab_triples()
        concepts = {s for s, p, o in triples if o == SKOS.Concept}
        self.assertTrue(concepts)
        for concept in concepts:
            with self.subTest(concept=str(concept)):
                languages = [
                    o.language for s, p, o in triples if s == concept and p == SKOS.prefLabel
                ]
                self.assertCountEqual(languages, ["de", "fr", "it", "en"])

    def test_reasons_resolve_in_scheme(self):
        concepts = {s for s, p, o in mutation_reason_vocab_triples() if o == SKOS.Concept}
        for _, p, o in self.triples:
            if p == MUTATION_REASON:
                self.assertIn(o, concepts)

    def test_rename_and_hierarchy_types(self):
        self.has(LD + "municipality/changeevent/2002", RDF.type, VL.ChangeOfName)
        self.has(LD + "municipality/changeevent/157", RDF.type, VL.ChangeInHierarchy)

    def test_b5_mode22(self):
        # legacy-parity: B5
        m = LD + "municipality/changeevent/2008"
        self.assertNotIn(t(m, RDF.type, VL.ChangeOfName), self.triples)
        d = LD + "district/changeevent/150"
        self.has(d, RDF.type, VL.ChangeOfName)
        self.assertEqual(
            self.objects(d, VL.predecessor), {URIRef(LD + "district/version/10100")}
        )
        self.assertEqual(
            self.objects(d, VL.successor), {URIRef(LD + "district/version/10101")}
        )

    def test_initial_recording(self):
        e = LD + "municipality/changeevent/1000_11001"
        for c in (VL.ChangeEvent, CH.MunicipalityChangeEvent, VL.InitialRecording):
            self.has(e, RDF.type, c)
        self.has(e, SCHEMA.validFrom, Literal("1960-01-01", datatype=XSD.date))
        self.has(e, VL.successor, LD + "municipality/version/11001")
        self.has(LD + "district/changeevent/1000_10100", RDF.type, CH.DistrictChangeEvent)

    def test_b6_mode25_no_start_event(self):
        # legacy-parity: B6
        self.assertEqual(self.objects(LD + "municipality/version/11008", VL.startEvent), set())
        self.assertEqual(self.about(LD + "municipality/changeevent/2004"), set())

    def test_b6_abolition_only_event(self):
        # legacy-parity: B6
        e = LD + "municipality/changeevent/2005"
        v = LD + "municipality/version/"
        self.assertEqual(
            self.about(e),
            {
                t(e, RDF.type, VL.ChangeEvent),
                t(e, VL.predecessor, v + "11008"),
                t(e, VL.predecessor, v + "11009"),
                t(e, VL.inVersionedIdentitySet, REG),
                t(e, MUTATION_REASON, ECH["mutationreason/29"]),
            },
        )

    def test_district_merge_event(self):
        e = LD + "district/changeevent/157"
        v = LD + "district/version/"
        self.has(e, RDF.type, VL.ChangeEvent)
        self.has(e, RDF.type, CH.DistrictChangeEvent)
        self.assertEqual(self.objects(e, VL.predecessor), {URIRef(v + "10102")})
        self.assertEqual(self.objects(e, VL.successor), {URIRef(v + "10104")})

    def nom(self, muni=(), dist=()):
        return Nomenclature("2026-01-01", [], list(dist), list(muni))

    def muni(self, **kw):
        base = {"historyMunicipalityId": "5"}
        base.update(kw)
        return base

    def test_required_fields(self):
        adm = dict(municipalityAdmissionNumber="9", municipalityAdmissionMode="21")
        self.assertEqual(event_triples(self.nom([self.muni(**adm)])), set())
        with_date = self.muni(municipalityAdmissionDate="2000-01-01", **adm)
        self.assertTrue(event_triples(self.nom([with_date])))
        for k in adm:
            rec = dict(with_date)
            del rec[k]
            self.assertEqual(event_triples(self.nom([rec])), set())
        ab = self.muni(
            municipalityAbolitionNumber="9",
            municipalityAbolitionMode="29",
            municipalityAbolitionDate="2000-01-01",
        )
        self.assertTrue(event_triples(self.nom([ab])))
        del ab["municipalityAbolitionMode"]
        self.assertEqual(event_triples(self.nom([ab])), set())

    def test_unknown_admission_mode_gives_nothing(self):
        rec = self.muni(
            municipalityAdmissionNumber="9",
            municipalityAdmissionMode="28",
            municipalityAdmissionDate="2000-01-01",
        )
        self.assertEqual(event_triples(self.nom([rec])), set())


class DescriptionTriplesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = make_test_config()
        cls.nom = parse_nomenclature(FIXTURE.read_bytes(), config.expected_namespace)
        cls.triples = description_triples(cls.nom)

    def objects(self, s, p):
        return {o for (s2, p2, o) in self.triples if s2 == URIRef(s) and p2 == p}

    def test_event_links_to_description(self):
        e = LD + "municipality/changeevent/2002"
        d = URIRef(e + "/description")
        self.assertEqual(self.objects(e, CH.changeEventDescription), {d})
        self.assertEqual({n.language for n in self.objects(str(d), SCHEMA.name)}, {"de", "fr", "it", "en"})
        self.assertEqual(self.objects(str(d), SCHEMA.identifier), {lit_int("2002")})

    def test_initial_recording_sorts_as_1000(self):
        d = LD + "municipality/changeevent/1000_11001/description"
        self.assertEqual(self.objects(d, SCHEMA.identifier), {lit_int("1000")})

    def test_district_events_are_described(self):
        e = LD + "district/changeevent/1000_10100"
        self.assertEqual(
            self.objects(e, CH.changeEventDescription), {URIRef(e + "/description")}
        )

    def test_only_existing_events_are_described(self):
        events = {s for s, p, o in event_triples(self.nom) if o == VL.ChangeEvent}
        described = {s for s, p, o in self.triples if p == CH.changeEventDescription}
        self.assertLessEqual(described, events)

    def test_event_without_rule_is_reported(self):
        record = {
            "historyMunicipalityId": "5",
            "municipalityLongName": "X",
            "municipalityAbolitionNumber": "9",
            "municipalityAbolitionMode": "30",
            "municipalityAbolitionDate": "2000-01-01",
        }
        nom = Nomenclature("2026-01-01", [], [], [record])
        with self.assertLogs("municipalities2lindas.src.mapper", "WARNING") as logs:
            self.assertEqual(description_triples(nom), set())
        self.assertIn("::warning::", logs.output[0])
        self.assertIn("municipality/changeevent/9", logs.output[0])


class InferenceAndGraphTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = make_test_config()
        cls.nom = parse_nomenclature(FIXTURE.read_bytes(), cls.config.expected_namespace)
        cls.graph = build_graph(cls.nom, cls.config)

    def test_version_chain_cross_product(self):
        mv = LD + "municipality/version/"
        for s, p, o in [
            (mv + "11001", VL.successor, mv + "11003"),
            (mv + "11002", VL.successor, mv + "11003"),
            (mv + "11003", VL.predecessor, mv + "11001"),
            (mv + "11003", VL.predecessor, mv + "11002"),
        ]:
            self.assertIn(t(s, p, o), self.graph)

    def test_b3_identity_typed_by_rule_only(self):
        s = URIRef(LD + "municipality/2")
        own = {(p, o) for (x, p, o) in self.graph if x == s}
        self.assertEqual(
            own,
            {
                (RDF.type, CH.Municipality),
                (SCHEMA.inDefinedTermSet, URIRef(LD + "dimension/municipality")),
            },
        )

    def test_place_hierarchy(self):
        m1, d101 = LD + "municipality/1", LD + "district/101"
        c1, c2, d201 = LD + "canton/1", LD + "canton/2", LD + "district/201"
        for s, p, o in [
            (m1, SCHEMA.containedInPlace, d101),
            (m1, SCHEMA.containedInPlace, c1),
            (m1, SCHEMA.containedInPlace, CHE),
            (c1, SCHEMA.containsPlace, m1),
            (d101, SCHEMA.hasPart, m1),
            (c2, SCHEMA.hasPart, d201),
        ]:
            self.assertIn(t(s, p, o), self.graph)
        self.assertNotIn(t(c1, SCHEMA.hasPart, m1), self.graph)

    def test_inferred_returns_only_new(self):
        base = (
            register_and_version_triples(self.nom, self.config)
            | identity_triples(self.nom, self.config)
            | event_triples(self.nom)
            | mutation_reason_vocab_triples()
            | description_triples(self.nom)
        )
        new = inferred_triples(base)
        self.assertTrue(new)
        self.assertEqual(new & base, set())
        self.assertEqual(base | new, self.graph)

    def test_build_graph_matches_golden(self):
        golden_path = FIXTURE.with_name("ech0071_v1_1_sample_expected.nt")
        old = rdflib.NORMALIZE_LITERALS
        rdflib.NORMALIZE_LITERALS = False
        try:
            g = rdflib.Graph()
            g.parse(golden_path, format="nt")
            expected = set(g)
        finally:
            rdflib.NORMALIZE_LITERALS = old
        # the golden file is the legacy output; strip what #1131 and #1147 add on top
        graph = (
            {x for x in self.graph if x[1] != MUTATION_REASON}
            - mutation_reason_vocab_triples()
            - description_triples(self.nom)
        )
        if graph != expected:
            diff = sorted(
                [("only-code",) + x for x in graph - expected]
                + [("only-golden",) + x for x in expected - graph],
                key=str,
            )
            print("\n".join(" ".join(str(p) for p in d) for d in diff))
        self.assertEqual(graph, expected)


if __name__ == "__main__":
    unittest.main()


class LiteralWhitespaceTest(unittest.TestCase):
    def test_numeric_and_date_literals_are_stripped(self):
        self.assertEqual(lit_int("\n 2 ").toPython(), 2)
        self.assertEqual(str(lit_int(" 2 ")), "2")
        self.assertEqual(str(lit_date(" 2026-01-01\n")), "2026-01-01")
