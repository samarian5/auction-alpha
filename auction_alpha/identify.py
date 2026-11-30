"""Product identification from auction text.

Deterministic first: brand dictionary, brand-specific part-number patterns,
generic MPN scoring, quantity and condition parsing. Multimodal review is a
separate, later stage; nothing here guesses a value.

Design rule: keep variant suffixes. "6ES7 214-1AG40-0XB0" and
"6ES7 214-1AG40-0XB1" are different products and must never be merged.
"""
from __future__ import annotations

import re
from typing import Any

from .models import IdentifiedItem, Lot
from .util import norm_mpn, norm_text

# ---------------------------------------------------------------------------
# Brands: (canonical, aliases). Alias matching is case-insensitive and
# word-bounded. Order matters only for display.
# ---------------------------------------------------------------------------
BRANDS: list[tuple[str, tuple[str, ...]]] = [
    ("Siemens", ("siemens", "simatic", "sinumerik", "siemens ag")),
    ("ABB", ("abb", "brown boveri")),
    ("Schneider Electric", ("schneider electric", "schneider", "telemecanique")),
    ("WAGO", ("wago",)),
    ("Omron", ("omron",)),
    ("Beckhoff", ("beckhoff",)),
    ("Phoenix Contact", ("phoenix contact", "phoenixcontact")),
    ("Keyence", ("keyence",)),
    ("SICK", ("sick ag", "sick sensor", "sick ") ),
    ("Festo", ("festo",)),
    ("Heidenhain", ("heidenhain",)),
    ("Fanuc", ("fanuc",)),
    ("SEW-Eurodrive", ("sew-eurodrive", "sew eurodrive", "sew")),
    ("Lenze", ("lenze",)),
    ("Danfoss", ("danfoss",)),
    ("Rexroth", ("rexroth", "bosch rexroth")),
    ("Parker", ("parker hannifin", "parker")),
    ("Bürkert", ("bürkert", "burkert")),
    ("Endress+Hauser", ("endress+hauser", "endress hauser", "e+h")),
    ("Pepperl+Fuchs", ("pepperl+fuchs", "pepperl fuchs")),
    ("Turck", ("turck",)),
    ("Balluff", ("balluff",)),
    ("ifm", ("ifm electronic", "ifm")),
    ("Baumer", ("baumer",)),
    ("Leuze", ("leuze",)),
    ("Cognex", ("cognex",)),
    ("Datalogic", ("datalogic",)),
    ("Zebra", ("zebra technologies", "zebra")),
    ("Fluke", ("fluke",)),
    ("Testo", ("testo",)),
    ("Mitutoyo", ("mitutoyo",)),
    ("Leica", ("leica geosystems", "leica")),
    ("Topcon", ("topcon",)),
    ("Trimble", ("trimble",)),
    ("Mettler Toledo", ("mettler toledo", "mettler")),
    ("Sartorius", ("sartorius",)),
    ("Ohaus", ("ohaus",)),
    ("WIKA", ("wika",)),
    ("VEGA", ("vega",)),
    ("Krohne", ("krohne",)),
    ("Sandvik", ("sandvik coromant", "sandvik")),
    ("Seco", ("seco tools", "seco")),
    ("Kennametal", ("kennametal",)),
    ("Walter", ("walter tools", "walter")),
    ("Iscar", ("iscar",)),
    ("Knipex", ("knipex",)),
    ("Wera", ("wera",)),
    ("Hazet", ("hazet",)),
    ("Snap-on", ("snap-on", "snap on")),
    ("Stahlwille", ("stahlwille",)),
    ("Gedore", ("gedore",)),
    ("Festool", ("festool",)),
    ("Hilti", ("hilti",)),
    ("Makita", ("makita",)),
    ("Milwaukee", ("milwaukee",)),
    ("DeWalt", ("dewalt",)),
    ("Bosch Professional", ("bosch professional", "bosch blau")),
    ("Bosch", ("bosch",)),
    ("Metabo", ("metabo",)),
    ("Ryobi", ("ryobi",)),
    ("Stihl", ("stihl",)),
    ("Husqvarna", ("husqvarna",)),
    ("Stabila", ("stabila",)),
    ("Wacker Neuson", ("wacker neuson",)),
    ("Atlas Copco", ("atlas copco",)),
    ("Kaeser", ("kaeser",)),
    ("Grundfos", ("grundfos",)),
    ("Wilo", ("wilo",)),
    ("KSB", ("ksb",)),
    ("Rittal", ("rittal",)),
    ("Pilz", ("pilz",)),
    ("Eaton", ("eaton",)),
    ("APC", ("apc",)),
    ("Intel", ("intel",)),
    ("AMD", ("amd",)),
    ("Supermicro", ("supermicro",)),
    ("Dell", ("dell",)),
    ("HP", ("hewlett packard", "hp")),
    ("Cisco", ("cisco",)),
    ("Juniper", ("juniper",)),
    ("NetApp", ("netapp",)),
    ("Mellanox", ("mellanox",)),
    ("Kingston", ("kingston",)),
    ("Samsung", ("samsung",)),
    ("Micron", ("micron",)),
    ("SK hynix", ("sk hynix", "hynix")),
    ("Seagate", ("seagate",)),
    ("Western Digital", ("western digital", "wd")),
    ("Ubiquiti", ("ubiquiti", "unifi")),
    ("Canon", ("canon",)),
    ("Sony", ("sony",)),
    ("Nikon", ("nikon",)),
    ("Sigma", ("sigma",)),
    ("Tamron", ("tamron",)),
    ("Shure", ("shure",)),
    ("Sennheiser", ("sennheiser",)),
    ("Audio-Technica", ("audio-technica", "audio technica")),
    ("Focusrite", ("focusrite",)),
    ("Shimano", ("shimano",)),
    ("SRAM", ("sram",)),
    ("Garmin", ("garmin",)),
    ("Geberit", ("geberit",)),
    ("Grohe", ("grohe",)),
    ("Hansgrohe", ("hansgrohe",)),
    ("LEGO", ("lego",)),
    ("Reverb", ("reverb",)),
    ("Telemecanique", ("telemecanique",)),
]

# Brand-specific part-number shapes. Patterns are applied to cleaned text.
MPN_PATTERNS: dict[str, list[str]] = {
    "Siemens": [
        r"\b6[A-Z]{2}\s?\d{3}\s?[- ]?\s?\d[A-Z]{2}\d{2}\s?[- ]?\s?\d[A-Z]{2}\d\b",  # 6ES7 214-1AG40-0XB0
        r"\b3[A-Z]{2}\d{4}\s?-\s?\d[A-Z]{2}\d{2}\b",                                  # 3RT2026-1BB40
        r"\b1[A-Z]{2}\d{2}\s?-\s?\d[A-Z]{2}\d{2}\b",
        r"\b6SL\d{4}\s?-\s?\d[A-Z]{2}\d{2}\s?-\s?\d[A-Z]{2}\d\b",
    ],
    "ABB": [r"\b(?:ACS|ACQ|DSQC|3HAC|1S[A-Z]{2}|ACS880|ACS580)[- ]?\d{3,5}[-A-Z0-9]{0,10}\b"],
    "Schneider Electric": [r"\b(?:TM221|TM241|TM251|ATV\d{2,3}|LC1D|LRD|XB4|XB5)[-A-Z0-9]{2,12}\b"],
    "Omron": [r"\b(?:CJ\d[MG]|CP1[ELH]|NX\d{3,4}|E3[ZX]|E2E|G9S[A-Z]?)[-A-Z0-9]{2,12}\b"],
    "Keyence": [r"\b(?:LR-[ZT]|LK-[GH]|IL-\d{3,4}|PZ-[GM]|FU-\d{3,4}|KV-\d{3,4}|GT2-|SR-\d{3,4})[-A-Z0-9]{0,10}\b"],
    "SICK": [r"\b(?:WT|WL|DT|DS|IM|UC|OD|LMS|TIM|MZT)[A-Z0-9]{2,4}-\d{3,6}\b"],
    "Festo": [r"\b(?:CPE|CPV|DSBC|DSNU|ADN|MS|VUVG|VUVS|DFM|DGSL)[- ]?\d{2,5}[-A-Z0-9]{0,10}\b"],
    "Fluke": [r"\b(?:Fluke\s+)?(?:1[0-9]{2}|2[0-9]{2}|3[0-9]{2}|7[0-9]{2}|8[0-9]{2})[A-Z]?(?:\s?[-/]\s?[A-Z0-9]{2,6})?\b"],
    "Mitutoyo": [r"\b(?:CD|MDC|ABSOLUTE|500|293|543|530|511|513)[- ]?\d{2,4}(?:-\d{1,3})?[A-Z]{0,3}\b"],
    "Sandvik": [r"\b(?:CNMG|DNMG|WNMG|VNMG|TNMG|SNMG|CCMT|DCMT|VCMT|R390|CoroMill)[- ]?\d{2,6}[-A-Z0-9]{0,12}\b"],
    "Knipex": [r"\b(?:87|86|85|74|78|95|97|98|00)\s?\d{2}\s?\d{3}\b"],
    "Wera": [r"\b(?:050|051|053)\d{6}\b"],
    "Festool": [r"\b(?:TS|CT|RO|ETS|DX|OF|PS|PSC|KAPEX|CLEANTEC)\s?\d{2,3}[A-Z]?\b"],
    "Hilti": [r"\b(?:TE|SF|SIW|SID|DCH|DD|VC|GX)\s?\d{1,3}[-A-Z0-9]{0,8}\b"],
    "Intel": [r"\b(?:Xeon\s+)?(?:E5|E7|Gold|Silver|Bronze|Platinum)\s?[- ]?\d{4}[A-Z0-9]{0,4}\b"],
}

CONDITION_NEW = (
    "brand new", "new in box", "new sealed", "sealed", "unused", "unbenutzt", "neu",
    "nieuw", "nuevo", "neuf", "new old stock", "nos", "ovp", "originalverpackt",
    "in original packaging", "never used", "unopened", "new",
)
CONDITION_TESTED = ("tested", "getestet", "geprüft", "working", "funktionsfähig", "serviced", "calibrated")
CONDITION_DEFECT = (
    "defect", "defective", "defekt", "for parts", "spare or repair", "spares or repair",
    "not working", "nicht funktionsfähig", "broken", "beschädigt", "damaged",
)
CONDITION_UNTESTED = (
    "untested", "ungetestet", "not tested", "as is", "wie besehen", "used", "gebraucht",
    "second hand", "secondhand", "occasions", "usato", "occasion",
)

STOP_TOKENS = {
    "EUR", "EURO", "VAT", "MWST", "NETTO", "BRUTTO", "PCS", "STK", "STUK", "SET",
    "NEW", "USED", "NEU", "GEBRAUCHT", "TESTED", "UNTESTED", "INCL", "WITH", "WITHOUT",
    "LOT", "PALLET", "BOX", "CARTON", "KG", "MM", "CM", "RPM", "KW", "VOLT", "AMP",
    "PHASE", "YEAR", "BAUJAHR", "MODEL", "TYPE", "SERIES", "SERIE",
}
UNIT_WORDS = re.compile(
    r"\b(?:mm|cm|m|kg|g|rpm|kw|kva|v|a|ah|hz|bar|psi|nm|kwp|ton|t|l|ml|w)\b", re.I
)
YEAR_RE = re.compile(r"\b(19[5-9]\d|20[0-3]\d)\b")
DIMENSION_RE = re.compile(r"\b\d{1,4}\s?[x×]\s?\d{1,4}(?:\s?[x×]\s?\d{1,4})?\b", re.I)
GENERIC_MPN = re.compile(r"\b(?=[A-Z0-9./-]*[A-Z])(?=[A-Z0-9./-]*\d)[A-Z0-9][A-Z0-9./-]{4,26}\b")

QTY_PATTERNS = [
    re.compile(r"\b(\d{1,3})\s?[x×]\s?(?=[A-Za-z])"),
    re.compile(r"\b[x×]\s?(\d{1,3})\b"),
    re.compile(r"\b(?:qty|quantity|menge|stück|stk\.?|stuks?|pcs\.?|pieces?|units?|sets?|packs?|boxes|boxen|kartons?)\s*[:.]?\s*(\d{1,3})\b", re.I),
    re.compile(r"\((\d{1,3})\s?(?:pcs|pieces|stk|stück|units|sets|boxes)\)", re.I),
    re.compile(r"\b(\d{1,3})\s?(?:pcs|pieces|stk\.?|stück|units|sets|boxes)\b", re.I),
]


def find_brand(text: str) -> tuple[str, str]:
    low = norm_text(text)
    best = ("", "")
    for canonical, aliases in BRANDS:
        for alias in aliases:
            a = norm_text(alias).strip()
            if not a:
                continue
            if re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", low):
                if len(a) > len(best[1]):
                    best = (canonical, a)
    return best


def extract_mpns(text: str, brand: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(raw: str, min_len: int = 5) -> None:
        raw = raw.strip(" .,;:()[]")
        key = norm_mpn(raw)
        if len(key) < min_len or key in seen:
            return
        seen.add(key)
        found.append(raw)

    for pattern in MPN_PATTERNS.get(brand, []):
        for m in re.finditer(pattern, text, re.I):
            raw = m.group(0)
            if brand and norm_text(raw).startswith(norm_text(brand)):
                raw = raw[len(brand):].strip(" -")
            add(raw, min_len=2)

    # Generic candidates, scored and only kept if they carry real structure.
    for m in GENERIC_MPN.finditer(text):
        tok = m.group(0)
        key = norm_mpn(tok)
        if key in STOP_TOKENS or len(key) < 5 or len(key) > 24:
            continue
        if sum(c.isdigit() for c in key) < 2 or sum(c.isalpha() for c in key) < 2:
            continue
        if YEAR_RE.fullmatch(tok) or DIMENSION_RE.search(tok):
            continue
        if UNIT_WORDS.fullmatch(tok):
            continue
        # Reject obvious words (no digits) already covered; reject all-alpha
        if tok.isalpha():
            continue
        add(tok)
    return found


def extract_family(text: str, brand: str) -> str:
    families = {
        "Siemens": [r"S7[-\s]?1200", r"S7[-\s]?1500", r"S7[-\s]?300", r"S7[-\s]?400", r"ET\s?200", r"Sinumerik\s?\w+"],
        "ABB": [r"ACS\s?\d{3}", r"ACQ\s?\d{3}", r"IRB\s?\d{4}"],
        "Omron": [r"CP1[ELH]", r"CJ\d[MG]", r"NX\d{3,4}"],
        "Keyence": [r"KV-\d{3,4}", r"IL-\d{3,4}", r"LR-[ZT]\w+"],
        "Fluke": [r"Fluke\s+\d{2,3}[A-Z]?"],
        "Mitutoyo": [r"(?:CD|MDC)[- ]?\d{2,3}"],
        "Sandvik": [r"CoroMill\s?\w+", r"CoroTurn\s?\w+"],
        "Festool": [r"(?:TS|CT|RO|ETS|OF|PS|KAPEX)\s?\d{2,3}"],
        "Intel": [r"Xeon\s+(?:E5|E7|Gold|Silver|Bronze|Platinum)\s?[- ]?\d{4}"],
    }
    for pattern in families.get(brand, []):
        m = re.search(pattern, text, re.I)
        if m:
            return re.sub(r"\s+", " ", m.group(0)).strip()
    # Fallback: brand followed by a token containing a digit
    if brand:
        m = re.search(rf"{re.escape(brand)}[^A-Za-z0-9]{{0,4}}([A-Z0-9][A-Z0-9-]{{1,10}}\d[A-Z0-9-]{{0,8}})", text, re.I)
        if m:
            return m.group(1)
    return ""


def extract_quantity(text: str, lot_qty: int | None = None) -> tuple[int, int | None]:
    if lot_qty and lot_qty > 0:
        return lot_qty, lot_qty
    for pattern in QTY_PATTERNS:
        m = pattern.search(text)
        if m:
            try:
                q = int(m.group(1))
                if 1 <= q <= 500:
                    return q, q
            except (ValueError, IndexError):
                pass
    return 1, None


def _has_any(text: str, terms: tuple[str, ...]) -> bool:
    for term in terms:
        if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text):
            return True
    return False


def extract_condition(text: str, raw: str = "") -> str:
    low = norm_text(text)
    raw_low = norm_text(raw)
    if raw_low in {"new", "brand_new", "nieuw", "neu"}:
        return "new"
    if _has_any(low, CONDITION_DEFECT):
        return "defective"
    if _has_any(low, CONDITION_NEW):
        return "new"
    if _has_any(low, CONDITION_UNTESTED):
        return "used_untested"
    if _has_any(low, CONDITION_TESTED):
        return "used_tested"
    return "unknown"


def identify(lot: Lot) -> IdentifiedItem:
    text = f"{lot.title}\n{lot.description}"
    brand, alias = find_brand(text)
    mpns = extract_mpns(text, brand)
    family = extract_family(text, brand)
    qty_min, qty_max = extract_quantity(text, lot.quantity)
    condition = extract_condition(text, lot.condition_raw)

    evidence: list[str] = []
    missing: list[str] = []
    if brand:
        evidence.append(f"brand match: {brand} ('{alias}')")
    else:
        missing.append("manufacturer")

    mpn = mpns[0] if mpns else None
    if mpn:
        evidence.append(f"part number candidate: {mpn}")
    else:
        missing.append("exact part number (MPN)")
    if family:
        evidence.append(f"model family: {family}")
    else:
        missing.append("model family")
    if qty_max is None:
        missing.append("exact quantity")

    if brand and mpn:
        conf = 0.88
        if MPN_PATTERNS.get(brand) and any(re.search(p, mpn, re.I) for p in MPN_PATTERNS[brand]):
            conf = 0.94
    elif brand and family:
        conf = 0.66
    elif brand:
        conf = 0.42
    elif mpn:
        conf = 0.35
    else:
        conf = 0.15

    if condition == "unknown":
        missing.append("condition")

    return IdentifiedItem(
        brand=brand,
        family=family,
        mpn=mpn,
        candidate_mpns=mpns[:5],
        quantity_min=qty_min,
        quantity_max=qty_max,
        condition=condition,
        identity_confidence=round(conf, 3),
        evidence=evidence,
        missing_information=missing,
        category=" / ".join(lot.category_path) if lot.category_path else "",
    )


def search_query(item: IdentifiedItem, fallback: str = "") -> str:
    if item.mpn:
        return f"{item.brand} {item.mpn}".strip()
    if item.brand and item.family:
        return f"{item.brand} {item.family}".strip()
    if item.brand:
        return item.brand
    return fallback


def brand_list_for_ui() -> list[dict[str, Any]]:
    return [{"brand": b, "aliases": list(a)} for b, a in BRANDS]
