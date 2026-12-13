"""Questionnaire key -> ERP form/label, plus option lists taken from research/erp JSON."""
import json
from functools import lru_cache
from pathlib import Path

RESEARCH = Path(__file__).resolve().parent.parent / "research" / "erp"

PARENT = [  # (suffix, ERP label, kind)
    ("millat", "Millatlar", "select"),
    ("fuqarolik", "Fuqaroligi", "select"),
    ("telefon", "Telefon raqami", "phone"),
    ("holati", "Holati", "select"),
    ("davlat", "Davlat", "select"),
    ("viloyat", "Viloyat", "select"),
    ("tuman", "Tuman", "select"),
    ("mahalla", "Mahalla fuqarolar yig‘ini", "select"),
    ("manzil", "Manzil", "text"),
    ("talim_turi", "Ta'lim turi", "select"),
    ("tashkilot_turi", "Tashkilot turi", "select"),
    ("tashkilot_nomi", "Tashkilot nomi", "remote"),
    ("darajasi", "Darajasi", "select"),
    ("mutaxassisligi", "Mutaxassisligi", "select"),
    ("talim_shakli", "Ta'lim shakli", "select"),
    ("diplom_turi", "Diplom turi", "select"),
]
EDU_SUFFIXES = {"talim_turi", "tashkilot_turi", "tashkilot_nomi", "darajasi", "mutaxassisligi", "talim_shakli", "diplom_turi"}

ADDRESS = [
    ("viloyat", "Viloyat", "select"),
    ("tuman", "Tuman", "select"),
    ("mahalla", "Mahalla fuqarolar yig‘ini", "select"),
    ("manzil", "Manzil", "text"),
]

EXTRA = [
    ("kim_bilan", "Kim bilan yashaydi"),
    ("xorijda", "Ota-onadan kim 3 oydan ortiq xorijda ishlaydi"),
    ("bolalar_soni", "Oiladagi bolalar soni"),
    ("til", "Uyda gaplashiladigan til"),
    ("yol_vaqti", "Maktabgacha yo'l vaqti"),
    ("qatnov", "Maktabga qatnov turi"),
    ("maktabgacha", "Maktabgacha ta'limga jalb qilinganmi?"),
    ("internet", "Uyda internet bormi?"),
    ("qurilma", "Uyda elektron ta'lim uchun qurilma"),
    ("ovqat", "Maktabda ovqatlanish holati"),
    ("togarak", "To'garak va sport seksiyalariga qatnashish"),
    ("repetitor", "Xususiy repetitor yoki o'quv markaziga qatnashish"),
    ("korish", "Ko'rishda"),
    ("eshitish", "Eshitishda"),
    ("yurish", "Yurishda"),
    ("organish", "O'rganishda"),
    ("muloqot", "Muloqotda"),
    ("kozoynak", "Ko'zoynak holati"),
    ("psixolog", "Psixolog kuzatuvidami"),
]


def columns() -> list[tuple[str, str]]:
    """All data columns as (key, human header)."""
    cols = []
    for rel, title in (("ota", "Ota"), ("ona", "Ona")):
        cols += [(f"{rel}_{s}", f"{title}: {label}") for s, label, _ in PARENT]
    cols += [(f"uy_{s}", f"Yashash manzili: {label}") for s, label, _ in ADDRESS]
    cols += [(f"q_{s}", f"Qo'shimcha: {label}") for s, label in EXTRA]
    return cols


def _load(name: str) -> dict:
    return json.loads((RESEARCH / name).read_text(encoding="utf-8"))


def _labels(field: dict) -> list[str]:
    return [o["label"] for o in field.get("options", []) if isinstance(o, dict)]


@lru_cache(maxsize=1)
def options() -> dict[str, list[str]]:
    """key -> allowed values, only for lists that do not depend on other fields."""
    rel = {f["label"]: f for f in _load("relatives_father.json")["fields"]}
    countries = _labels(rel["Fuqaroligi"])
    edu = _load("dependent_fields.json")["education"]["by_talim_turi"]
    addr = _load("address_fields.json")["values"]
    mahalla = [m["label"] for m in addr["mahallalar"]]
    out: dict[str, list[str]] = {}
    for p in ("ota", "ona"):
        out[f"{p}_millat"] = _labels(rel["Millatlar"])
        out[f"{p}_fuqarolik"] = countries
        out[f"{p}_davlat"] = countries
        out[f"{p}_holati"] = _labels(rel["Holati"])
        out[f"{p}_viloyat"] = _labels(rel["Viloyat"])
        out[f"{p}_tuman"] = [addr["tuman"]]  # ponytail: only Chirchiq shahri collected; add tumans if scope widens
        out[f"{p}_mahalla"] = mahalla
        out[f"{p}_talim_turi"] = [e["talim_turi"] for e in edu]
        out[f"{p}_tashkilot_turi"] = sorted({o["tashkilot_turi"] for e in edu for o in e["tashkilot_turi_options"]})
        out[f"{p}_darajasi"] = sorted({d for e in edu for d in e["darajasi_options"]})
        out[f"{p}_talim_shakli"] = ["Kunduzgi", "Kechki", "Sirtqi", "Dual ta'lim"]
        out[f"{p}_diplom_turi"] = ["Imtiyozli diplom", "Oddiy diplom"]
    out["uy_viloyat"] = out["ota_viloyat"]
    out["uy_tuman"] = out["ota_tuman"]
    out["uy_mahalla"] = mahalla
    extra = {f["label"]: [o["label"] for o in f.get("options", [])] for f in _load("student_additional_info.json")["fields"]}
    for key, label in EXTRA:
        if extra.get(label):
            out[f"q_{key}"] = extra[label]
    return out


@lru_cache(maxsize=1)
def edu_rules() -> dict[str, dict[str, list[str]]]:
    """talim_turi -> {'tashkilot_turi', 'darajasi', 'talim_shakli', 'diplom_turi': [...]}; empty list = ERP hides the field."""
    edu = _load("dependent_fields.json")["education"]["by_talim_turi"]
    return {e["talim_turi"]: {"tashkilot_turi": [o["tashkilot_turi"] for o in e["tashkilot_turi_options"]],
                              "darajasi": e["darajasi_options"], "talim_shakli": e["talim_shakli_options"],
                              "diplom_turi": e["diplom_turi_options"]} for e in edu}
