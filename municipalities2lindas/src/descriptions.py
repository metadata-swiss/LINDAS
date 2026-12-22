"""Multilingual texts saying what happened in a change event.

Ported and corrected from the BFH notebook swiss/ptbd, notebooks/1_change_events.ipynb.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

MUNICIPALITY = "municipality"
DISTRICT = "district"

Texts = Dict[str, str]


@dataclass(frozen=True)
class Party:
    """One version on either side of an event."""

    name: str
    mode: str
    entry_mode: str = ""
    canton: str = ""
    district: str = ""
    number: str = ""


_AND = {"de": "und", "fr": "et", "it": "e", "en": "and"}

# BFS entry modes 12 and 13 are areas that are not political municipalities.
_KIND = {
    "11": {
        "de": "der Gemeinde",
        "de_for": "die Gemeinde",
        "fr": "de la commune",
        "fr_for": "la commune",
        "it": "del comune",
        "it_for": "il comune",
        "en": "the municipality",
    },
    "12": {
        "de": "des gemeindefreien Gebiets",
        "de_for": "das gemeindefreie Gebiet",
        "fr": "du territoire non communal",
        "fr_for": "le territoire non communal",
        "it": "del territorio non comunale",
        "it_for": "il territorio non comunale",
        "en": "the unincorporated area",
    },
    "13": {
        "de": "des kantonalen Seeanteils",
        "de_for": "den kantonalen Seeanteil",
        "fr": "de la partie cantonale du lac",
        "fr_for": "la partie cantonale du lac",
        "it": "della parte cantonale del lago",
        "it_for": "la parte cantonale del lago",
        "en": "the cantonal lake area",
    },
}

# French "de" contracts with the article or common noun a name starts with.
_FR_DE = (
    ("Le ", "du "),
    ("Les ", "des "),
    ("District ", "du district "),
    ("Canton ", "du canton "),
    ("Arrondissement ", "de l'arrondissement "),
    ("Région ", "de la région "),
)
_FR_TO = (
    ("Le ", "au "),
    ("Les ", "aux "),
    ("District ", "au district "),
    ("Canton ", "au canton "),
    ("Arrondissement ", "à l'arrondissement "),
    ("Région ", "à la région "),
)
# Mute H is listed by name: German names and "Haute-..." keep "de".
_FR_ELIDED = tuple("AEIOUYÀÂÉÈÊÎÔÛÄÖÜ") + (
    "Hauterive",
    "Hauteville",
    "Hennens",
    "Henniez",
    "Hermance",
    "Hermenches",
    "Hé",
)


def _fr_de(name: str) -> str:
    for start, replacement in _FR_DE:
        if name.startswith(start):
            return replacement + name[len(start) :]
    return f"d'{name}" if name.startswith(_FR_ELIDED) else f"de {name}"


def _fr_to(name: str) -> str:
    for start, replacement in _FR_TO:
        if name.startswith(start):
            return replacement + name[len(start) :]
    return f"à {name}"


def _join(items: List[str], lang: str) -> str:
    if len(items) < 2:
        return "".join(items)
    return f"{', '.join(items[:-1])} {_AND[lang]} {items[-1]}"


def _names(parties: List[Party]) -> Dict[str, str]:
    """Joined names per language; "fr_de" repeats the preposition per name."""
    names = sorted(x.name for x in parties)
    joined = {lang: _join(names, lang) for lang in _AND}
    joined["fr_de"] = _join([_fr_de(n) for n in names], "fr")
    return joined


def _combine(old: List[Party], new: List[Party]) -> Optional[Texts]:
    """Merger, separation, or for districts a reorganisation of many into many."""
    a, b = _names(old), _names(new)
    if len(old) >= 2 and len(new) == 1:
        return {
            "de": f"Fusion von {a['de']} zu {b['de']}",
            "fr": f"Fusion {a['fr_de']} en {b['fr']}",
            "it": f"Fusione di {a['it']} in {b['it']}",
            "en": f"Merger of {a['en']} into {b['en']}",
        }
    if len(old) == 1 and len(new) >= 2:
        return {
            "de": f"Trennung von {a['de']} in {b['de']}",
            "fr": f"Séparation {a['fr_de']} en {b['fr']}",
            "it": f"Separazione di {a['it']} in {b['it']}",
            "en": f"Separation of {a['en']} into {b['en']}",
        }
    if len(old) >= 2 and len(new) >= 2:
        return {
            "de": f"Neugliederung von {a['de']} in {b['de']}",
            "fr": f"Réorganisation {a['fr_de']} en {b['fr']}",
            "it": f"Riorganizzazione di {a['it']} in {b['it']}",
            "en": f"Reorganisation of {a['en']} into {b['en']}",
        }
    return None


def _initial(level: str, party: Party) -> Texts:
    x = party.name
    if level == DISTRICT:
        return {
            "de": f"Ersterfassung von {x}",
            "fr": f"Enregistrement initial {_fr_de(x)}",
            "it": f"Prima registrazione di {x}",
            "en": f"Initial recording of {x}",
        }
    kind = _KIND.get(party.entry_mode, _KIND["11"])
    return {
        "de": f"Ersterfassung {kind['de']} {x}",
        "fr": f"Enregistrement initial {kind['fr']} {x}",
        "it": f"Prima registrazione {kind['it']} {x}",
        "en": f"Initial recording of {kind['en']} {x}",
    }


def _creation(party: Party) -> Texts:
    x = party.name
    return {
        "de": f"Neugründung von {x}",
        "fr": f"Création {_fr_de(x)}",
        "it": f"Costituzione di {x}",
        "en": f"Creation of {x}",
    }


def _incorporation(old: List[Party], new: List[Party]) -> Optional[Texts]:
    absorbed = [x for x in old if x.mode == "29"]
    absorbers = [x for x in old if x.mode == "26"]
    if not absorbed or len(absorbers) != len(new):
        return None
    former = {x.number: x.name for x in absorbers if x.number}
    targets = {lang: [] for lang in _AND}
    for target in sorted(new, key=lambda x: x.name):
        # A lone absorber is the target's predecessor even if its number changed.
        if len(absorbers) == 1:
            before = absorbers[0].name
        else:
            before = former.get(target.number, target.name)
        notes = {"de": "vormals", "fr": "anciennement", "it": "in precedenza", "en": "formerly"}
        for lang, note in notes.items():
            suffix = f" ({note} {before})" if before != target.name else ""
            targets[lang].append(target.name + suffix)
    a, b = _names(absorbed), {lang: _join(v, lang) for lang, v in targets.items()}
    return {
        "de": f"Eingemeindung von {a['de']} in {b['de']}",
        "fr": f"Incorporation {a['fr_de']} dans {b['fr']}",
        "it": f"Incorporazione di {a['it']} in {b['it']}",
        "en": f"Incorporation of {a['en']} into {b['en']}",
    }


def _excorporation(old: List[Party], new: List[Party]) -> Optional[Texts]:
    created = [x for x in new if x.mode == "21"]
    parents = [x for x in new if x.mode == "26"]
    if not created or len(parents) != len(old):
        return None
    a, b = _names(created), _names(parents)
    return {
        "de": f"Ausgemeindung von {a['de']} aus {b['de']}",
        "fr": f"Détachement {a['fr_de']} {b['fr_de']}",
        "it": f"Distacco di {a['it']} da {b['it']}",
        "en": f"Separation of {a['en']} from {b['en']}",
    }


def _renaming(before: Party, after: Party) -> Texts:
    a, b = before.name, after.name
    return {
        "de": f"Namensänderung von {a} zu {b}",
        "fr": f"Changement de nom {_fr_de(a)} en {b}",
        "it": f"Cambiamento di nome da {a} a {b}",
        "en": f"Name change from {a} to {b}",
    }


def _renumbering(party: Party) -> Texts:
    x = party.name
    return {
        "de": f"Formale Neunummerierung von {x}",
        "fr": f"Renumérotation formelle {_fr_de(x)}",
        "it": f"Rinumerazione formale di {x}",
        "en": f"Formal renumbering of {x}",
    }


def _reassignment(before: Party, after: Party) -> Texts:
    x = after.name
    if before.canton != after.canton:
        a, b = before.canton, after.canton
        return {
            "de": f"Kantonswechsel von {x} von {a} zu {b}",
            "fr": f"Changement de canton {_fr_de(x)} de {a} à {b}",
            "it": f"Cambiamento di cantone di {x} da {a} a {b}",
            "en": f"Canton change of {x} from {a} to {b}",
        }
    a, b = before.district, after.district
    if a != b:
        return {
            "de": f"Bezirkswechsel von {x}: von {a} zu {b}",
            "fr": f"Changement de district {_fr_de(x)} : {_fr_de(a)} {_fr_to(b)}",
            "it": f"Cambiamento di distretto di {x}: da {a} a {b}",
            "en": f"District change of {x}: from {a} to {b}",
        }
    # Another district entry of the same name, e.g. with a new district number.
    return {
        "de": f"Bezirkswechsel von {x} (Bezirksname unverändert: {a})",
        "fr": f"Changement de district {_fr_de(x)} (nom du district inchangé : {a})",
        "it": f"Cambiamento di distretto di {x} (nome del distretto invariato: {a})",
        "en": f"District change of {x} (district name unchanged: {a})",
    }


def _district_renaming(before: Party, after: Party) -> Texts:
    """A municipality whose district got a new name."""
    x, a, b = after.name, before.district, after.district
    kind = _KIND.get(after.entry_mode, _KIND["11"])
    texts = {
        "de": f"Bezirksumbenennung für {kind['de_for']} {x}",
        "fr": f"Changement de nom de district pour {kind['fr_for']} {x}",
        "it": f"Cambiamento di nome di distretto per {kind['it_for']} {x}",
        "en": f"District renaming for {kind['en']} {x}",
    }
    if a != b:
        texts["de"] += f": von {a} zu {b}"
        texts["fr"] += f" : {_fr_de(a)} {_fr_to(b)}"
        texts["it"] += f": da {a} a {b}"
        texts["en"] += f": from {a} to {b}"
    return texts


def _lacks_value(level: str, old: List[Party], new: List[Party]) -> bool:
    """Whether a text would have a blank where a name or abbreviation belongs."""
    if not all(x.name for x in old + new):
        return True
    if level == DISTRICT or len(old) != 1 or len(new) != 1:
        return False
    before, after, mode = old[0], new[0], new[0].mode
    if mode == "24" and before.canton != after.canton:
        return not (before.canton and after.canton)
    if mode == "24":
        return not (before.district and after.district)
    # an unchanged district is left out of the renaming text
    if mode == "22" and before.district != after.district:
        return not (before.district and after.district)
    return False


def describe(level: str, old: List[Party], new: List[Party]) -> Optional[Texts]:
    """Texts by language for one event, or None if no rule fits or a value is blank.

    `old` are the versions the event abolishes, `new` the ones it admits.
    """
    if _lacks_value(level, old, new):
        return None
    abolished = {x.mode for x in old}
    admitted = {x.mode for x in new}
    modes = (abolished, admitted)
    one_to_one = len(old) == 1 and len(new) == 1

    if not old and len(new) == 1:
        if admitted == {"20"}:
            return _initial(level, new[0])
        if admitted == {"21"} and level == DISTRICT:
            return _creation(new[0])
    if modes == ({"29"}, {"21"}):
        return _combine(old, new)
    # e.g. the districts and district-free area of a canton becoming one unit
    if level == DISTRICT and modes == ({"22", "29"}, {"22"}) and len(new) == 1:
        return _combine(old, new)
    if modes == ({"26", "29"}, {"26"}):
        return _incorporation(old, new)
    if modes == ({"26"}, {"21", "26"}):
        return _excorporation(old, new)
    if modes == ({"26"}, {"26"}) and len(old) == len(new) >= 2:
        a = _names(old)
        return {
            "de": f"Gebietsabtausch zwischen {a['de']}",
            "fr": f"Échange territorial entre {a['fr']}",
            "it": f"Scambio territoriale tra {a['it']}",
            "en": f"Territorial exchange between {a['en']}",
        }
    if not one_to_one or abolished != admitted:
        return None
    before, after = old[0], new[0]
    if admitted == {"23"}:
        return _renaming(before, after)
    if admitted == {"22"}:
        rename = _renaming if level == DISTRICT else _district_renaming
        return rename(before, after)
    if admitted == {"24"}:
        return _reassignment(before, after)
    if admitted == {"27"}:
        return _renumbering(after)
    return None
