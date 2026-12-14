"""Local storage with synthetic data only."""
import pytest

from sdm import rules, store
from sdm.fields import options


def test_seed_dictionaries(tmp_path):
    con = store.connect(tmp_path / "t.sqlite")
    assert [r[1] for r in store.nationalities(con)] == ["Узбек", "Русский", "Татарин", "Казах", "Кыргыз"]
    assert all(v in options()["ota_millat"] for v, *_ in store.nationalities(con))  # exact ERP values
    ms = store.mahallas(con, "Chirchiq shahri")
    assert len(ms) == 49 and all(m["erp_label"] in options()["uy_mahalla"] for m in ms)
    paired = {m["name"]: m["pair"] for m in ms if m["pair"]}
    assert len(paired) == 6 and paired["Бобур"].endswith("Zahiriddin Muhammad Bobur MFY")  # linked, not merged
    assert store.mahallas(con, "Boshqa tuman") == []
    with pytest.raises(ValueError):
        store.add_nationality(con, "Marslik", "Марсианин")  # not in ERP -> refused
    store.add_nationality(con, "Belarus", "Белорус")
    assert ("Belarus", "Белорус", 1) in store.nationalities(con)


def test_merge_priority_and_validation(tmp_path):
    con = store.connect(tmp_path / "t.sqlite")
    dflt = store.default_template(con)
    full_q = {k: v[0] for k, v in options().items() if k.startswith("q_")} | {"q_bolalar_soni": "2"}
    store.save_template(con, dflt, store.DEFAULT_TEMPLATE, store.template_values(con, dflt) | full_q | {"q_internet": "Ha"})
    b = store.save_template(con, None, "B", {"q_internet": "Yo'q", "uy_manzil": "Test 1"})
    store.add_student(con, "1", "Test A")
    store.add_student(con, "2", "Test B", b)
    store.update_student(con, "2", "Test B", b, {"q_til": options()["q_til"][1], "uy#2_manzil": "Test 2"})
    a, s = store.record(con, "1"), store.record(con, "2")
    assert a["q_internet"] == "Ha" and a["uy_tuman"] == "Chirchiq shahri" and a["ota_davlat"] == "O‘ZBEKISTON"
    assert s["q_internet"] == "Yo'q" and s["uy_manzil"] == "Test 1"            # template B over default
    assert s["q_til"] == options()["q_til"][1] and s["uy#2_manzil"] == "Test 2"  # student over template
    assert rules.validate(a) == []
    assert any("hammasi" in e for e in rules.validate(dict(a, q_til="")))
    assert any("mos emas" in e for e in rules.validate(dict(a, ota_talim_turi="Oliy ta'lim", ota_tashkilot_turi="Kollej")))
    with pytest.raises(ValueError):
        store.delete_template(con, b)  # used by student 2
    with pytest.raises(ValueError):
        store.delete_template(con, dflt)
    with pytest.raises(ValueError):
        store.add_student(con, "12a")
    assert not store.add_student(con, "1")  # duplicate ignored, data kept
    store.delete_student(con, "2")
    assert store.student_values(con, "2") == {} and [r[0] for r in store.students(con)] == ["1"]


def test_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "BACKUPS", tmp_path / "bk")
    con = store.connect(tmp_path / "t.sqlite")
    store.add_student(con, "7", "Test")
    dst = store.backup(con)
    assert dst and store.backup(con) is None  # once a day automatically
    assert store.connect(dst).execute("SELECT erp_id FROM student").fetchall() == [("7",)]


def test_institution_registry(tmp_path):
    con = store.connect(tmp_path / "t.sqlite")
    store.replace_institutions(con, [("Kollej", "Old", 1)])
    store.replace_institutions(con, [("Kasb-hunar maktabi", "B maktab", 7), ("Kasb-hunar maktabi", "A maktab", 5)])
    store.save_specialties(con, "A maktab", ["Agronom"])
    assert store.institutions(con, "Kasb-hunar maktabi") == ["A maktab", "B maktab"]
    assert store.institutions(con, "Kollej") == [] and store.institutions_count(con) == 2  # old registry replaced
    assert store.institution_id(con, "Kasb-hunar maktabi", "B maktab") == 7
    assert store.institution_id(con, "Kollej", "B maktab") is None
    assert store.specialties(con, "A maktab") == ["Agronom"]


def test_institution_migration(tmp_path):
    import sqlite3
    p = tmp_path / "old.sqlite"
    sqlite3.connect(p).executescript("CREATE TABLE institution(name TEXT, tashkilot_turi TEXT, PRIMARY KEY(name, tashkilot_turi));")
    con = store.connect(p)
    store.replace_institutions(con, [("Kollej", "X", 3)])
    assert store.institution_id(con, "Kollej", "X") == 3


def test_matches_query():
    from sdm.erp import matches_query
    assert matches_query("Chirchiq O‘qituvchilar kolleji", "chirchiq o'qit")
    assert not matches_query("Toshkent kolleji", "chirchiq")


def test_same_text_is_script_blind():
    from sdm.erp import same_text
    assert same_text("Ўзбек", "Oʼzbek")
    assert same_text("Тошкент вилояти", "Toshkent viloyati")
    assert same_text("Ота ва она билан", "Ota va ona bilan")
    assert same_text("Чирчиқ шаҳри", "Chirchiq shahri")
    assert same_text("ЎЗБЕКИСТОН", "O‘ZBEKISTON")
    assert same_text("Ота", "Ota") and not same_text("Она", "Ota")
    assert not same_text("Рус", "Oʼzbek")


def test_to_cyrillic_and_institution_names():
    from sdm.erp import same_text, to_cyrillic
    assert to_cyrillic("Chirchiq sanoat") == "чирчиқ саноат"
    assert to_cyrillic("O‘zbekiston g‘alla") == "ўзбекистон ғалла"
    assert same_text("Чирчиқ саноат касб-хунар коллежи", "Chirchiq sanoat kasb-hunar kolleji")
    assert same_text("Касб-ҳунар мактаби", "Kasb-hunar maktabi")


def test_pick_exact_then_single_near_match():
    from sdm.erp import pick
    opts = ["Электр стансиялар ва подстансиялар электр жиҳозлари", "Электр тармоқлари ва жиҳозларини ишлатиш", "Электромонтёр"]
    assert pick(opts, "Electromontyor") is None  # not near enough
    assert pick(opts, "Elektr tarmoqlari va jihozlari ishlatish") == 1
    assert pick(opts + [opts[1]], "Elektr tarmoqlari va jihozlari ishlatish") == 1  # duplicates are no rivals
    assert pick(["Рус", "Ўзбек"], "Oʼzbek") == 1
    assert pick(["Kollej 1", "Kollej 2"], "Kollej 3") is None  # two rivals -> no guess
