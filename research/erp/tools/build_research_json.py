"""Build final research JSONs from raw devtools dumps, keeping only non-identifying dictionaries.

One-off: python research/erp/tools/build_research_json.py  (raw/ is deleted afterwards).
"""
import json
from pathlib import Path

ERP = Path(__file__).resolve().parent.parent
RAW = ERP / "raw"
DATE = "2026-12-13"


def load(name):
    t = (RAW / name).read_text(encoding="utf-8")
    return json.loads(t[t.index("{"): t.rindex("}") + 1])  # devtools prepends a header line


def opts(labels):
    return [{"label": x} for x in labels]  # vue-select exposes labels only; no DOM value attr


def by_label(selects):
    return {s["label"].rstrip(" *"): s["options"] for s in selects}


o1 = by_label(load("ota_vselect_options.json")["selects"])
o2 = by_label(load("ota_vselect_options_2.json")["selects"])
add = load("additional_info_options.json")
VS = {"kind": "vue-select", "tag": "div.v-select > input.vs__search", "type": "search", "name": None, "id": None, "searchable": True, "multiple": False}
DEP = "dependent list — options depend on parent selection; not recorded (would reveal the person's data)"

relative_fields = [
    {"block": "F.I.Sh", "label": "Sharifi / Ismi / Otasining ismi / Tug‘ilgan sanasi / JSHSHIR / Seriyasi", "kind": "read-only text", "note": "filled from E-GOV via 'Hujjatni yangilash'; not editable, not automated"},
    {**VS, "block": "Asosiy", "label": "Millatlar", "required": True, "option_count": len(o1["Millatlar"]), "options": opts(o1["Millatlar"])},
    {**VS, "block": "Asosiy", "label": "Fuqaroligi", "required": True, "option_count": len(o1["Fuqaroligi"]), "options": opts(o1["Fuqaroligi"]), "note": "same list as Davlat"},
    {"block": "Asosiy", "label": "Telefon raqami", "kind": "input", "tag": "input", "type": "text", "placeholder": "+998-(__)___-__-__", "required": False, "id": "uid-* (generated, unstable)", "mask": "+998-(__)___-__-__", "sensitive": True},
    {**VS, "block": "Asosiy", "label": "Holati", "required": True, "option_count": 3, "options": opts(o2["Holati"])},
    {"block": "Asosiy", "label": "Vafot etgan", "kind": "checkbox", "tag": "input", "type": "checkbox", "name": "relative-hasdied", "value": "true", "required": False, "note": "switch with labels 'Vafot etgan' / 'Yo'q' (single checkbox)"},
    {**VS, "block": "Yashash joyi ma'lumotlari", "label": "Davlat", "required": True, "option_count": len(o2["Davlat"]), "options_ref": "same as Fuqaroligi"},
    {**VS, "block": "Yashash joyi ma'lumotlari", "label": "Viloyat", "required": True, "option_count": len(o2["Viloyat"]), "options": opts(o2["Viloyat"]), "depends_on": ["Davlat"]},
    {**VS, "block": "Yashash joyi ma'lumotlari", "label": "Tuman", "required": True, "depends_on": ["Viloyat"], "options": DEP},
    {**VS, "block": "Yashash joyi ma'lumotlari", "label": "Mahalla fuqarolar yig‘ini", "required": False, "depends_on": ["Tuman"], "options": DEP, "option_format": "'<code>-<stir>-<name>'"},
    {"block": "Yashash joyi ma'lumotlari", "label": "Manzil", "kind": "input", "tag": "input", "type": "text", "placeholder": "Manzil", "required": True, "id": "uid-* (generated, unstable)", "sensitive": True},
    {**VS, "block": "Ta'lim", "label": "Ta'lim turi", "required": False, "option_count": 5,
     "options": opts(["O‘rta maxsus", "Professional Ta'lim", "Oliy ta'lim", "Ixtisoslashtirilgan maktab", "11 yillik ta'lim"])},
    {**VS, "block": "Ta'lim", "label": "Tashkilot turi", "required": False, "depends_on": ["Tashkilot nomi (selected institution)"], "options": DEP,
     "note": "changing Ta'lim turi did NOT change this list -> derived from the chosen institution; feeds institutionTypeId of Tashkilot nomi search"},
    {"block": "Ta'lim", "label": "Tashkilot nomi", "kind": "vselect2-remote", "tag": "div.vselect2 > input.vselect2__search", "type": "text",
     "placeholder": "Quyidagilardan tanlang...", "required": False,
     "options": "remote, paged (50) virtual list (.vue-recycle-scroller, items .vselect2__option)",
     "data_source": "GET erp-api.maktab.uz/mvdiplom/InstitutionOldNames/GetAllInstitutionOld?PageLimit=50&Search=<q>&offset=<n>&institutionTypeId=<id>",
     "observed_samples": ["Chirchiq shahar kasb-hunar maktabi", "Olot qishloq xo'jaligi kasb-hunar kolleji", "Olot politexnika va sport kasb-hunar kolleji",
                          "Olot xizmat ko'rsatish kasb-hunar kolleji", "Olot tuman kasb-hunar maktabi", "Olot iqtisodiyot kasb-hunar kolleji"],
     "note": "ERP's own institution registry. List opens on .vselect2__control mousedown; synthetic 'input' event did not render search results — needs real keyboard typing (Playwright press_sequentially)."},
    {**VS, "block": "Ta'lim", "label": "Darajasi", "required": False, "depends_on": ["Tashkilot nomi"], "options": DEP},
    {**VS, "block": "Ta'lim", "label": "Mutaxassisligi", "required": False, "depends_on": ["Tashkilot nomi", "Darajasi"], "options": DEP},
    {**VS, "block": "Ta'lim", "label": "Ta'lim shakli", "required": False, "depends_on": ["Tashkilot nomi"], "options": DEP},
    {**VS, "block": "Ta'lim", "label": "Diplom turi", "required": False, "option_count": 2, "options": opts(["Imtiyozli diplom", "Oddiy diplom"])},
]


def relative(rel):
    return {
        "section": f"relatives_{'father' if rel == 'Ota' else 'mother'}", "relation": rel, "researched_at": DATE,
        "navigation": ["/PersonalInfo/Student -> search -> a:has(svg.bi-pencil)", "tab a[role=tab] 'Qarindoshlari'",
                       f"row td == '{rel}' -> svg.bi-pencil", "modal #RelativeFormModal (modal-xl, modal-dialog-scrollable)"],
        "qarindoshlari_table_columns": ["Amallar", "Qarindoshlik darajasi", "Sharifi", "Ismi", "Otasining ismi", "Tug‘ilgan sanasi", "Vafot etgan sanasi"],
        "qarindoshlari_tab_buttons": ["Vasiyni olib kelish", "Hujjatni yangilash"],
        "modal_buttons": {"save": "Saqlash (NOT pressed)", "cancel": "Orqaga (verified: discards changes)", "other": ["Hujjatni yangilash", "Qo‘shish", "×"]},
        "interaction_notes": ["vue-select opens on focus/mousedown of .vs__search only after scrollIntoView (modal is scrollable)",
                              "pick option: mousedown on li.vs__dropdown-option",
                              "Escape inside vue-select bubbles to the bootstrap-vue modal and CLOSES it — never send Escape"],
        "fields": relative_fields,
    }


SECTIONS = {
    "Oila va yashash sharoiti": ["Kim bilan yashaydi", "Ota-onadan kim 3 oydan ortiq xorijda ishlaydi", "Oiladagi bolalar soni"],
    "Til va qatnov": ["Uyda gaplashiladigan til", "Maktabgacha yo'l vaqti", "Maktabga qatnov turi"],
    "Maktabgacha ta'lim va uyda o'qish sharoiti": ["Maktabgacha ta'limga jalb qilinganmi?", "Uyda internet bormi?", "Uyda elektron ta'lim uchun qurilma"],
    "Maktab hayoti": ["Maktabda ovqatlanish holati", "To'garak va sport seksiyalariga qatnashish", "Xususiy repetitor yoki o'quv markaziga qatnashish"],
    "Kundalik faoliyatdagi qiyinchiliklar": ["Ko'rishda", "Eshitishda", "Yurishda", "O'rganishda", "Muloqotda"],
    "Tibbiy va psixologik kuzatuv": ["Ko'zoynak holati", "Psixolog kuzatuvidami"],
}
sel = {s["label"]: s for s in add["selects"]}
add_fields = []
for sec, labels in SECTIONS.items():
    for lab in labels:
        if lab == "Oiladagi bolalar soni":
            add_fields.append({"section": sec, "label": lab, "kind": "input", "tag": "input", "type": "text", "required": False,
                               "id": "uid-* (generated, unstable)", "value_shape": "integer (free text, no maxlength)"})
            continue
        s = sel[lab]
        add_fields.append({"section": sec, **VS, "label": lab, "required": False, "option_count": len(s["options"]), "options": opts(s["options"])})

additional = {
    "section": "student_additional_info", "researched_at": DATE,
    "navigation": ["student edit page -> button 'O'quvchi kartochkasiga o'tish'",
                   "/StudentReports/StudentCard?docseries=..&docnumber=..&dateofbirth=.. (URL carries PII — never log it)",
                   "button 'Qoʻshimcha maʻlumotlar' (btn-outline-primary) swaps content in place, no modal",
                   "view mode: all v-select have .vs--disabled; button 'O‘zgartirish' -> edit mode; 'Saqlash' appears"],
    "card_lookup_form": {"Hujjat turi": [{"label": "Tugʼilganlik toʼgʼrisida guvohnoma", "value": "1"}, {"label": "Pasport (Xorijga chiqish)", "value": "2"},
                                         {"label": "Fuqaroligi boʼlmagan shaxsga berilgan hujjat", "value": "3"}, {"label": "Chet el fuqarosining hujjati", "value": "4"},
                                         {"label": "ID-karta", "value": "5"}],
                         "other_inputs": ["Seriya (native select, ~50 series codes)", "Raqami", "JSHSHIR", "Tug‘ilgan sanasi"]},
    "required_markers": "no field marked with '*'; server-side required-ness unknown (would need Saqlash — not tested)",
    "fields": add_fields,
    "buttons": {"edit": "O‘zgartirish", "save": "Saqlash (NOT pressed)", "cancel": "none in UI — page reload discards (verified)"},
}

for name, data in [("relatives_father.json", relative("Ota")), ("relatives_mother.json", relative("Ona")), ("student_additional_info.json", additional)]:
    (ERP / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", name, len(data["fields"]), "fields")
