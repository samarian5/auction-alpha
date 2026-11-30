from auction_alpha.identify import extract_mpns, extract_quantity, identify, norm_mpn
from auction_alpha.models import Lot


def lot(title: str, desc: str = "", qty=None, condition="NOT_CHECKED") -> Lot:
    return Lot(source="t", lot_id="t:1", external_id="1", display_id="1", title=title,
               url="", description=desc, quantity=qty, condition_raw=condition)


def test_siemens_order_number_kept_intact():
    item = identify(lot("Siemens SIMATIC S7-1200 CPU 1214C 6ES7214-1AG40-0XB0"))
    assert item.brand == "Siemens"
    assert norm_mpn(item.mpn) == "6ES72141AG400XB0"
    assert item.identity_confidence >= 0.85
    assert "S7-1200" in item.family.replace("S7 1200", "S7-1200")


def test_variant_suffix_is_not_merged():
    a = identify(lot("Siemens 6ES7214-1AG40-0XB0"))
    b = identify(lot("Siemens 6ES7214-1AG40-0XB1"))
    assert a.mpn != b.mpn
    assert norm_mpn(a.mpn) != norm_mpn(b.mpn)


def test_quantity_patterns():
    assert extract_quantity("12x Siemens S7-1200")[0] == 12
    assert extract_quantity("Konvolut, 6 Stück Fluke 179")[0] == 6
    assert extract_quantity("Qty: 25 pcs Knipex")[0] == 25
    assert extract_quantity("Lot of measuring instruments")[0] == 1
    assert extract_quantity("x4 Festool CT 26", None)[0] == 4


def test_condition_detection_multilingual():
    assert identify(lot("Fluke 179", condition="NEW")).condition == "new"
    assert identify(lot("Fluke 179, gebraucht, ungetestet")).condition == "used_untested"
    assert identify(lot("Siemens S7-1200 defekt")).condition == "defective"
    assert identify(lot("Siemens S7-1200, tested working")).condition == "used_tested"


def test_family_without_mpn_is_lower_confidence():
    full = identify(lot("Siemens 6ES7214-1AG40-0XB0"))
    fam = identify(lot("Siemens SIMATIC S7-1200 PLC"))
    assert fam.mpn is None
    assert fam.identity_confidence < full.identity_confidence
    assert "exact part number (MPN)" in fam.missing_information


def test_unknown_text_stays_unknown():
    item = identify(lot("Pallet with various industrial components"))
    assert item.mpn is None
    assert item.identity_confidence < 0.5
