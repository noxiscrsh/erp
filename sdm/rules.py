"""Questionnaire checks before filling (moved from the Excel module). Messages never contain sensitive values."""
from .fields import columns, edu_rules, options

SAFE_TO_SHOW = ("millat", "fuqarolik", "holati", "davlat", "viloyat", "tuman", "mahalla", "talim", "tashkilot",
                "darajasi", "mutaxassisligi", "diplom", "q_")


def validate(rec: dict) -> list[str]:
    """Human-readable problems; empty list = OK."""
    errs = []
    if not str(rec.get("erp_id", "")).isdigit():
        errs.append("ERP ID bo'sh yoki raqam emas")
    opts = options()
    for key, header in columns():
        v = rec.get(key, "")
        if v and key in opts and v not in opts[key]:
            shown = f" '{v}'" if any(s in key for s in SAFE_TO_SHOW) else ""
            errs.append(f"{header}: ERP ro'yxatida yo'q qiymat{shown}")
    for p in ("ota", "ona"):
        rule = edu_rules().get(rec.get(f"{p}_talim_turi"))
        if not rule:
            continue
        for sub in ("tashkilot_turi", "darajasi"):
            v = rec.get(f"{p}_{sub}")
            if v and v not in rule[sub]:
                errs.append(f"{p}: '{v}' {rec[f'{p}_talim_turi']} uchun mos emas ({sub})")
    q = [(k, h) for k, h in columns() if k.startswith("q_")]
    missing = [h.split(": ", 1)[1] for k, h in q if not rec.get(k)]
    if missing and len(missing) < len(q):  # ERP shows Saqlash only when all 19 are filled
        errs.append(f"Qo'shimcha: hammasi to'ldirilishi kerak, bo'sh: {', '.join(missing)}")
    n = str(rec.get("q_bolalar_soni", ""))
    if n and not n.isdigit():
        errs.append("Oiladagi bolalar soni raqam bo'lishi kerak")
    return errs
