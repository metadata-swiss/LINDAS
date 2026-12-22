import unittest

from municipalities2lindas.src.descriptions import (
    DISTRICT,
    MUNICIPALITY,
    Party,
    describe,
)


def p(name, mode, **kw):
    return Party(name=name, mode=mode, **kw)


def text(old, new, level=MUNICIPALITY):
    return describe(level, old, new)


class MunicipalityTextTest(unittest.TestCase):
    def test_initial_recording(self):
        self.assertEqual(
            text([], [p("Brugg", "20")]),
            {
                "de": "Ersterfassung der Gemeinde Brugg",
                "fr": "Enregistrement initial de la commune Brugg",
                "it": "Prima registrazione del comune Brugg",
                "en": "Initial recording of the municipality Brugg",
            },
        )

    def test_initial_recording_of_non_political_areas(self):
        area = text([], [p("Staatswald Galm", "20", entry_mode="12")])
        self.assertEqual(area["de"], "Ersterfassung des gemeindefreien Gebiets Staatswald Galm")
        self.assertEqual(area["fr"], "Enregistrement initial du territoire non communal Staatswald Galm")
        lake = text([], [p("Sihlsee", "20", entry_mode="13")])
        self.assertEqual(lake["de"], "Ersterfassung des kantonalen Seeanteils Sihlsee")
        self.assertEqual(lake["en"], "Initial recording of the cantonal lake area Sihlsee")

    def test_incorporation(self):
        got = text(
            [p("Villnachern", "29"), p("Brugg", "26", number="4095")],
            [p("Brugg", "26", number="4095")],
        )
        self.assertEqual(
            got,
            {
                "de": "Eingemeindung von Villnachern in Brugg",
                "fr": "Incorporation de Villnachern dans Brugg",
                "it": "Incorporazione di Villnachern in Brugg",
                "en": "Incorporation of Villnachern into Brugg",
            },
        )

    def test_incorporation_with_rename(self):
        got = text(
            [p("Patzen-Fardün", "29", number="3709"), p("Donath", "26", number="3705")],
            [p("Donat", "26", number="3705")],
        )
        self.assertEqual(got["de"], "Eingemeindung von Patzen-Fardün in Donat (vormals Donath)")
        self.assertEqual(got["en"], "Incorporation of Patzen-Fardün into Donat (formerly Donath)")

    def test_incorporation_with_rename_and_new_number(self):
        got = text(
            [p("B", "29", number="3"), p("A", "26", number="1")],
            [p("A2", "26", number="2")],
        )
        self.assertEqual(got["de"], "Eingemeindung von B in A2 (vormals A)")

    def test_merger(self):
        got = text([p("Bex", "29"), p("Aigle", "29")], [p("Chablais", "21")])
        self.assertEqual(got["de"], "Fusion von Aigle und Bex zu Chablais")
        self.assertEqual(got["fr"], "Fusion d'Aigle et de Bex en Chablais")
        self.assertEqual(got["en"], "Merger of Aigle and Bex into Chablais")

    def test_separation(self):
        got = text([p("Bözberg", "29")], [p("Unterbözberg", "21"), p("Oberbözberg", "21")])
        self.assertEqual(got["de"], "Trennung von Bözberg in Oberbözberg und Unterbözberg")

    def test_excorporation(self):
        got = text(
            [p("Bolligen", "26")],
            [p("Ittigen", "21"), p("Bolligen", "26"), p("Ostermundigen", "21")],
        )
        self.assertEqual(got["de"], "Ausgemeindung von Ittigen und Ostermundigen aus Bolligen")
        self.assertEqual(got["fr"], "Détachement d'Ittigen et d'Ostermundigen de Bolligen")
        self.assertEqual(got["it"], "Distacco di Ittigen e Ostermundigen da Bolligen")
        self.assertEqual(got["en"], "Separation of Ittigen and Ostermundigen from Bolligen")

    def test_territorial_exchange(self):
        got = text(
            [p("Wängi", "26"), p("Wittenwil", "26")], [p("Wängi", "26"), p("Wittenwil", "26")]
        )
        self.assertEqual(got["de"], "Gebietsabtausch zwischen Wittenwil und Wängi")

    def test_name_change(self):
        got = text([p("Le Pont", "23")], [p("Aubonne", "23")])
        self.assertEqual(got["fr"], "Changement de nom du Pont en Aubonne")
        self.assertEqual(got["it"], "Cambiamento di nome da Le Pont a Aubonne")

    def test_formal_renumbering(self):
        got = text([p("Les Bois", "27")], [p("Les Bois", "27")])
        self.assertEqual(
            got,
            {
                "de": "Formale Neunummerierung von Les Bois",
                "fr": "Renumérotation formelle des Bois",
                "it": "Rinumerazione formale di Les Bois",
                "en": "Formal renumbering of Les Bois",
            },
        )

    def test_canton_change_names_both_cantons(self):
        got = text(
            [p("Le Bémont (BE)", "24", canton="BE")], [p("Le Bémont (JU)", "24", canton="JU")]
        )
        self.assertEqual(got["de"], "Kantonswechsel von Le Bémont (JU) von BE zu JU")
        self.assertEqual(got["en"], "Canton change of Le Bémont (JU) from BE to JU")

    def test_district_change_with_and_without_a_new_district_name(self):
        def change(a, b):
            return text(
                [p("Wil", "24", canton="SG", district=a)],
                [p("Wil", "24", canton="SG", district=b)],
            )

        self.assertEqual(change("Bezirk A", "Bezirk B")["de"], "Bezirkswechsel von Wil: von Bezirk A zu Bezirk B")
        self.assertEqual(
            change("Bezirk A", "Bezirk A"),
            {
                "de": "Bezirkswechsel von Wil (Bezirksname unverändert: Bezirk A)",
                "fr": "Changement de district de Wil (nom du district inchangé : Bezirk A)",
                "it": "Cambiamento di distretto di Wil (nome del distretto invariato: Bezirk A)",
                "en": "District change of Wil (district name unchanged: Bezirk A)",
            },
        )

    def test_french_contracts_to_before_a_district(self):
        got = text(
            [p("Bercher", "24", district="District de Moudon")],
            [p("Bercher", "24", district="District d'Echallens")],
        )
        self.assertEqual(
            got["fr"],
            "Changement de district de Bercher : du district de Moudon au district d'Echallens",
        )

    def test_french_elides_before_a_mute_h_only(self):
        def fr(name):
            return text([p(name, "29"), p("Zug", "29")], [p("X", "21")])["fr"]

        for name in ("Hauterive (NE)", "Hauteville", "Hennens", "Henniez", "Hermance", "Hermenches", "Hérémence"):
            with self.subTest(name=name):
                self.assertIn(f"d'{name}", fr(name))
        for name in ("Habkern", "Haute-Sorne", "Hermetschwil", "Herisau"):
            with self.subTest(name=name):
                self.assertIn(f"de {name}", fr(name))

    def test_district_renaming_of_a_municipality(self):
        got = text(
            [p("Härkingen", "22", district="Bezirk Balsthal-Gäu")],
            [p("Härkingen", "22", district="Bezirk Gäu")],
        )
        self.assertEqual(
            got["de"],
            "Bezirksumbenennung für die Gemeinde Härkingen: von Bezirk Balsthal-Gäu zu Bezirk Gäu",
        )


class DistrictTextTest(unittest.TestCase):
    def test_initial_recording(self):
        got = text([], [p("District d'Aigle", "20")], DISTRICT)
        self.assertEqual(got["de"], "Ersterfassung von District d'Aigle")
        self.assertEqual(got["fr"], "Enregistrement initial du district d'Aigle")

    def test_new_district(self):
        got = text([], [p("District de Moutier", "21")], DISTRICT)
        self.assertEqual(got["de"], "Neugründung von District de Moutier")
        self.assertEqual(got["en"], "Creation of District de Moutier")

    def test_reorganisation_of_many_into_many(self):
        got = text(
            [p("Amt B", "29"), p("Amt A", "29")],
            [p("Wahlkreis D", "21"), p("Wahlkreis C", "21")],
            DISTRICT,
        )
        self.assertEqual(got["de"], "Neugliederung von Amt A und Amt B in Wahlkreis C und Wahlkreis D")

    def test_merger_with_mixed_modes(self):
        got = text(
            [p("Région sans district NE", "22"), p("District de Boudry", "29")],
            [p("Canton de Neuchâtel", "22")],
            DISTRICT,
        )
        self.assertEqual(
            got["de"], "Fusion von District de Boudry und Région sans district NE zu Canton de Neuchâtel"
        )

    def test_name_change(self):
        got = text([p("Bezirk Thal alt", "22")], [p("Bezirk Thal", "22")], DISTRICT)
        self.assertEqual(got["de"], "Namensänderung von Bezirk Thal alt zu Bezirk Thal")

    def test_canton_change(self):
        got = text(
            [p("District de Delémont", "24", canton="BE")],
            [p("District de Delémont", "24", canton="JU")],
            DISTRICT,
        )
        self.assertEqual(got["de"], "Kantonswechsel von District de Delémont von BE zu JU")


class MissingNameTest(unittest.TestCase):
    def test_blank_version_name_gives_no_text(self):
        self.assertIsNone(text([], [p("", "20")]))
        self.assertIsNone(text([p("", "29"), p("B", "29")], [p("C", "21")]))

    def test_blank_district_or_canton_gives_no_text(self):
        for mode, field in (("24", "district"), ("22", "district"), ("24", "canton")):
            with self.subTest(mode=mode, field=field):
                old, new = p("A", mode, **{field: ""}), p("A", mode, **{field: "X"})
                self.assertIsNone(text([old], [new]))
                self.assertIsNone(text([new], [old]))

    def test_unused_blank_district_does_not_matter(self):
        self.assertIsNotNone(text([p("A", "23")], [p("B", "23")]))


class NoRuleTest(unittest.TestCase):
    def test_unknown_combinations_give_none(self):
        self.assertIsNone(text([p("A", "30")], [p("B", "30")]))
        # right modes, wrong number of participants
        self.assertIsNone(text([p("A", "23"), p("B", "23")], [p("C", "23")]))
        self.assertIsNone(text([p("A", "29")], [p("B", "21")]))
        self.assertIsNone(text([p("A", "26")], [p("A", "26")]))
        self.assertIsNone(text([], []))


if __name__ == "__main__":
    unittest.main()
