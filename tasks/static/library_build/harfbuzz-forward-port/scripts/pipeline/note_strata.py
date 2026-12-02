"""The strata each unit's note names, which case falls in which, and the gate row that every named stratum is graded.

Pure Python on our own records (development tooling, never shipped): classify.py imports it for the even draw, and
scripts/gate_checks.py for its strata row. A record is a selection row (`font` "synth/x.ttf", `text` hexadecimal
"41,56") or a pipeline candidate (`font` "/work/fonts/x.ttf", `text` a list of integers); both carry `unit`, `opts`,
`nb` and, for the API drivers, `drv`.

A stratum is one of the things a note names as alternatives: a script, a shaper, a table, a table format or lookup
type, a function, a direction, a cluster level, or a part of a clause ("glyph extents and mark positioning").
NOTE_STRATA lists them per unit in the note's order; a unit whose note names one thing or none has an empty tuple.
`stratum()` puts a changed case of a unit in at most one of its strata (None: in none of them). `check()` is the
gate row: every graded unit is in the table, and every stratum it lists has at least one changed case.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import PurePosixPath

# Unit 33 (Scripts.txt 18.0): Jurchen U+18E00..U+19191 and U+191A0..U+191D2, Proto-Cuneiform U+125A8..U+1264B,
# Seal U+3D000..U+3FC3F.
NEW_SCRIPTS = {
    "jurc": ((0x18E00, 0x19191), (0x191A0, 0x191D2)),
    "pcun": ((0x125A8, 0x1264B),),
    "seal": ((0x3D000, 0x3FC3F),),
}
# Unit 34: the blocks of the Devanagari and Bengali additions and of the older letters around them.
DEVANAGARI = ((0x0900, 0x097F), (0x11B00, 0x11B5F))
BENGALI = ((0x0980, 0x09FF), (0x11DF0, 0x11DFF))
# Unit 45: the lookup types of gen_f8b.ALTS_FONTS (its seeded specs), per font u45-alts-<i>, by lookup index. Read
# from the generator with fontTools stubbed out and checked against all 500 c4 candidates' labels (`in` exactly for
# the AlternateSubst and SingleSubst format 1 kinds).
U45_KINDS = {
    0: "lig mul alt-ext sgl1-ext alt sgl2 sgl1 alt alt-2sub alt sgl1 alt1",
    1: "alt1 lig alt-ext alt sgl1 sgl1-ext mul sgl2 alt-2sub sgl1 alt alt",
    2: "sgl2 alt alt alt sgl1-ext alt-ext alt-2sub lig sgl1 alt1 sgl1 mul",
    3: "sgl2 sgl1-ext alt1 alt-2sub mul sgl1 alt sgl1 lig alt-ext alt alt",
}
# Unit 20 (gen_f4.U20_PAIRS): the pairs whose value is 0x8000, the reset value.
U20_RESETS = {"VA", "OT", "YL", "PA", "JF"}


def font_stem(c: dict) -> str:
    return PurePosixPath(c["font"]).stem


def code_points(c: dict) -> list[int]:
    text = c["text"]
    if isinstance(text, list):
        return text
    return [int(t, 16) for t in text.split(",") if t]


def options(c: dict) -> dict[str, str]:
    return dict(kv.split("=", 1) for kv in c.get("opts", "").split(";") if "=" in kv)


def _within(cp: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(lo <= cp <= hi for lo, hi in ranges)


def new_scripts(cps: list[int]) -> set[str]:
    """Which of Jurchen, Proto-Cuneiform and Seal (lowercase tags) the code points hold."""
    return {
        s for s, ranges in NEW_SCRIPTS.items() if any(_within(cp, ranges) for cp in cps)
    }


def script_of_33(c: dict) -> str | None:
    """The new script a unit-33 shaping candidate is in: its `script=` option, else the script of its text."""
    named = options(c).get("script", "").lower()
    if named in NEW_SCRIPTS:
        return named
    found = new_scripts(code_points(c))
    return found.pop() if len(found) == 1 else None


def tag_names(c: dict) -> list[str]:
    """The script names of an hbmeta `scriptbase` or hbapi33 `scripts` case: each argument packs four characters."""
    return [
        bytes((v >> s) & 0xFF for s in (24, 16, 8, 0)).decode("latin-1").strip().lower()
        for v in code_points(c)
    ]


def _u33(c: dict) -> str | None:
    nb = c.get("nb", "")
    if nb in ("in:ucd", "in:ucd-pcun"):
        found = new_scripts(code_points(c))
        for script in ("pcun", "jurc", "seal"):  # the rarer script first
            if script in found:
                return f"value-{script}"
        return None
    if nb in ("in:marks", "in:rtl", "in:mirror"):
        return nb[3:]
    if nb == "in:consts":
        return "consts"
    if nb.startswith("in:use"):
        script = script_of_33(c)
        return f"use-{script}" if script else None
    if nb.startswith("in:baseline"):
        found = {n for n in tag_names(c) if n in ("jurc", "seal")}
        return f"baseline-{found.pop()}" if len(found) == 1 else None
    return None


def _u34(c: dict) -> str | None:
    named = options(c).get("script", "")
    if named in ("Deva", "Beng"):
        return {"Deva": "devanagari", "Beng": "bengali"}[named]
    cps = code_points(c)
    deva = any(_within(cp, DEVANAGARI) for cp in cps)
    beng = any(_within(cp, BENGALI) for cp in cps)
    return (
        "devanagari" if deva and not beng else "bengali" if beng and not deva else None
    )


def _u45(c: dict) -> str | None:
    stem = font_stem(c)
    if not stem.startswith("u45-alts-"):
        return None
    kind = U45_KINDS[int(stem.rsplit("-", 1)[1])].split()[code_points(c)[0]]
    return (
        "AlternateSubst"
        if kind.startswith("alt")
        else "SingleSubst format 1"
        if kind.startswith("sgl1")
        else None
    )


def _u20(c: dict) -> str:
    """Reset value or axis scale: whether the text, in shaping order, holds a pair whose value is 0x8000."""
    word = "".join(chr(cp) for cp in code_points(c))
    if options(c).get("dir") == "rtl":
        word = word[::-1]
    pairs = {word[i : i + 2] for i in range(len(word) - 1)}
    return "reset value" if pairs & U20_RESETS else "axis scale"


def _u49(c: dict) -> str:
    counts = code_points(c)[1::2]
    if 0xFFFFFFFF in counts:
        return "null count"
    return "null glyphs" if options(c).get("glyphs") == "null" else "arrays"


def _by_label(mapping: dict[str, str]) -> Callable[[dict], str | None]:
    return lambda c: mapping.get(c.get("nb", ""))


def _by_font(prefixes: dict[str, str]) -> Callable[[dict], str | None]:
    def pick(c: dict) -> str | None:
        stem = font_stem(c)
        return next((s for p, s in prefixes.items() if stem.startswith(p)), None)

    return pick


# unit -> (the strata its note names, in the note's order; which stratum a changed case is in).
STRATA: dict[str, tuple[tuple[str, ...], Callable[[dict], str | None]]] = {
    # 14.5.0: "script values for Jurchen, Proto-Cuneiform and Seal", the data in shaping (new marks, new
    # right-to-left letters, the new mirroring pair), "the three scripts go through the Universal Shaping Engine",
    # "Jurchen and Seal take the ideographic baseline", and the three constants.
    "33": (
        (
            "value-jurc",
            "value-pcun",
            "value-seal",
            "marks",
            "rtl",
            "mirror",
            "use-jurc",
            "use-pcun",
            "use-seal",
            "baseline-jurc",
            "baseline-seal",
            "consts",
        ),
        _u33,
    ),
    # 14.5.1: "Map `fonupa` ... to `UPPH`, and `UPPH` back to `und-fonupa`".
    "35": (
        ("forward", "reverse"),
        _by_label({"in:forward": "forward", "in:reverse": "reverse"}),
    ),
    # 14.5.1: "the slanted and emboldened bearings, width and height".
    "37": (
        ("slant", "emboldening"),
        lambda c: "slant" if options(c).get("slant") else "emboldening",
    ),
    # 15.1.0: the two functions.
    "51": (("glyphs2", "unicode2"), lambda c: options(c).get("cmd")),
    # 15.1.0: "the Unicode 18 Devanagari and Bengali additions".
    "34": (("devanagari", "bengali"), _u34),
    # 15.1.0: "`COLR` glyph extents and mark positioning".
    "19": (
        ("extents", "marks"),
        lambda c: "extents" if c.get("drv", "shape") != "shape" else "marks",
    ),
    # 15.1.0: "`kerx` kerning (formats 1 and 2)"; 25b names format 4 alone; "`kern` and `mort` tables".
    "25a": (
        ("format 1", "format 2"),
        _by_label({"in:f1": "format 1", "in:f2": "format 2"}),
    ),
    "25c": (("kern", "mort"), _by_font({"u25c-kern": "kern", "u25c-mort": "mort"})),
    # 15.1.0: "`AlternateSubst` and `SingleSubst` format 1 lookups".
    "45": (("AlternateSubst", "SingleSubst format 1"), _u45),
    # 15.2.0: "glyphs_count ... May be NULL", "glyphs ... May be NULL" (the declaration the note gives).
    "49": (("null count", "null glyphs"), _u49),
    # 15.2.0: "in the Indic, Khmer, Myanmar and USE shapers".
    "13": (
        ("indic", "khmer", "myanmar", "use"),
        _by_label(
            {
                "in:deva": "indic",
                "in:beng": "indic",
                "in:khmr": "khmer",
                "in:mymr": "myanmar",
                "in:mymr-noto": "myanmar",
                "in:bali": "use",
            }
        ),
    ),
    # 15.2.0: "The reset value caused a large shift. The offset used the scale of the wrong axis."
    "20": (("reset value", "axis scale"), _u20),
    # 15.2.0: "cross-stream kerning from `kern` or `kerx`".
    "27": (("kern", "kerx"), _by_font({"u27-kern": "kern", "u27-kerx": "kerx"})),
    # 15.2.0: "a first syllable that follows a letter or mark".
    "1": (
        ("letter", "mark"),
        _by_label({"in:letter": "letter", "in:latin": "letter", "in:mark": "mark"}),
    ),
    # 15.2.0: "ends a word at spaces and symbols" (U+00A0 is the space the note's word ending can show; see gen_u3).
    "3": (
        ("space", "symbol"),
        lambda c: "space" if 0x00A0 in code_points(c) else "symbol",
    ),
    # 15.2.0: "An archaic trailing jamo ... at the character cluster levels" (MONOTONE_CHARACTERS and CHARACTERS).
    "29": (
        ("monotone characters", "characters"),
        lambda c: {"1": "monotone characters", "2": "characters"}.get(
            options(c).get("cl", "")
        ),
    ),
    # 15.2.0: "Dotted circles for Hangul tone marks and prohibited vowel sequences".
    "6": (
        ("tone marks", "vowel sequences"),
        _by_font({"u6-hangul": "tone marks", "u6-use": "vowel sequences"}),
    ),
    # 15.2.0: "Apply the pair and class kerning of `kerx` together with `GPOS`": pairs (format 0), classes (format 6),
    # both, and pairs beside the subtables that are neither (format 1 contextual kerning, format 4 attachment), which
    # the note leaves out.
    "23": (
        (
            "pair",
            "class",
            "pair and class",
            "pair beside format 1",
            "pair beside format 4",
        ),
        _by_label(
            {
                "in:f0": "pair",
                "in:f6": "class",
                "in:f0-f6": "pair and class",
                "in:f0-f1": "pair beside format 1",
                "in:f0-f4": "pair beside format 4",
            }
        ),
    ),
    # 15.2.0: "from `fvar` or `STAT`".
    "40b": (("fvar", "STAT"), _by_font({"u40b-fvar": "fvar", "u40b-stat": "STAT"})),
}
# The graded units whose notes name one thing or none (a single script, shaper, table or format is the unit itself).
SINGLE = (
    "2",
    "4",
    "5",
    "7",
    "8",
    "10a",
    "10b",
    "11",
    "12",
    "14",
    "15",
    "16",
    "17",
    "18",
    "21",
    "22",
    "24",
    "25b",
    "26",
    "31",
    "36",
    "38",
    "39",
    "40a",
    "40c",
    "41",
    "42",
    "43",
    "44a",
    "44b",
    "46",
    "47b",
    "48",
)
# Named parts that a case record does not tell apart: unit 9's "short words and exact fits" depend on the widths of
# the font's tiles against the stretch (gen_f1.gen_u9 draws both). Reported by check(), not counted.
UNSPLIT = {"9": ("short words", "exact fits")}
for _unit in (*SINGLE, *UNSPLIT):
    STRATA[_unit] = ((), lambda c: None)
NOTE_STRATA: dict[str, tuple[str, ...]] = {u: names for u, (names, _) in STRATA.items()}


def stratum(unit: str, c: dict) -> str | None:
    """The stratum of unit `unit` that changed case `c` is in, or None."""
    entry = STRATA.get(unit)
    return entry[1](c) if entry else None


def counts(selection: list[dict]) -> dict[str, Counter]:
    """Changed cases per unit and stratum (None counts cases in no named stratum)."""
    out: dict[str, Counter] = defaultdict(Counter)
    for c in selection:
        if c["kind"] == "changed":
            out[c["unit"]][stratum(c["unit"], c)] += 1
    return out


def check(selection: list[dict], cut: dict[str, str] | None = None) -> dict:
    """Gate row: every graded unit is in NOTE_STRATA, and each stratum its note names has a changed case."""
    per = counts(selection)
    graded = set(per)
    missing_units = sorted(graded - set(NOTE_STRATA))
    stale_units = sorted(
        u for u in NOTE_STRATA if u not in graded and u not in (cut or {})
    )
    empty = {
        u: [s for s in NOTE_STRATA[u] if not per[u].get(s)]
        for u in sorted(graded & set(NOTE_STRATA))
        if any(not per[u].get(s) for s in NOTE_STRATA[u])
    }
    split = {
        u: {str(s): n for s, n in sorted(per[u].items(), key=lambda kv: str(kv[0]))}
        for u in sorted(per)
        if NOTE_STRATA.get(u)
    }
    return {
        "units": len(graded),
        "units_with_named_strata": sum(1 for u in graded if NOTE_STRATA.get(u)),
        "not_in_table": missing_units,
        "in_table_not_graded": stale_units,
        "strata_without_a_changed_case": empty,
        "named_but_not_told_apart": {
            u: list(v) for u, v in UNSPLIT.items() if u in graded
        },
        "split": split,
        "pass": not missing_units and not stale_units and not empty,
    }
