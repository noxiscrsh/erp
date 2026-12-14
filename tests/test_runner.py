"""Safety rules of the fill pipeline, with a fake ERP (no browser, synthetic data)."""
from sdm import erp, runner

REC = {"erp_id": "1", "uy_viloyat": "Toshkent viloyati", "uy_manzil": "Test 1"}


def _fake(monkeypatch, changed):
    calls = []
    monkeypatch.setattr(erp, "open_student", lambda page, i: None)
    monkeypatch.setattr(erp, "open_address", lambda page: "modal")
    monkeypatch.setattr(erp, "fill_fields", lambda m, plan: list(changed))
    monkeypatch.setattr(erp, "empty_fields", lambda m: [])
    monkeypatch.setattr(erp, "save_modal", lambda m: calls.append("save"))
    monkeypatch.setattr(erp, "close_modal_without_saving", lambda m: calls.append("close"))
    return calls


def _run(tmp_path, dry, answer, asked):
    con = runner.db(tmp_path / "p.sqlite")
    hooks = runner.Hooks(confirm=lambda *a: asked.append(a) or answer)
    ok = runner.fill_queue(None, con, [REC, dict(REC, erp_id="2")], dry, False, hooks)
    return con, ok


def test_dry_run_never_asks_or_saves(tmp_path, monkeypatch):
    calls, asked = _fake(monkeypatch, ["Manzil"]), []
    con, ok = _run(tmp_path, True, "save", asked)
    assert ok and not asked and "save" not in calls
    assert runner.statuses(con)["1"]["uy"][0] == "dry-ok"


def test_save_only_after_confirm_and_never_twice(tmp_path, monkeypatch):
    calls, asked = _fake(monkeypatch, ["Manzil"]), []
    con, _ = _run(tmp_path, False, "save", asked)
    assert calls.count("save") == 2 and len(asked) == 2  # one question per form, per student
    asked.clear()
    runner.fill_queue(None, con, [REC], False, False, runner.Hooks(confirm=lambda *a: asked.append(a) or "save"))
    assert not asked and calls.count("save") == 2  # already saved -> not re-submitted


def test_skip_and_stop_close_without_saving(tmp_path, monkeypatch):
    calls, asked = _fake(monkeypatch, ["Manzil"]), []
    con, ok = _run(tmp_path, False, "stop", asked)
    assert not ok and len(asked) == 1 and "save" not in calls and calls == ["close"]
    assert "2" not in runner.statuses(con)  # queue stopped before next student


def test_unchanged_form_is_not_saved(tmp_path, monkeypatch):
    calls, asked = _fake(monkeypatch, []), []
    con, _ = _run(tmp_path, False, "save", asked)
    assert not asked and "save" not in calls and runner.statuses(con)["1"]["uy"][0] == "unchanged"


def test_error_in_one_student_does_not_stop_queue(tmp_path, monkeypatch):
    _fake(monkeypatch, ["Manzil"])
    monkeypatch.setattr(erp, "open_student", lambda page, i: (_ for _ in ()).throw(TimeoutError("x")) if i == "1" else None)
    con, ok = _run(tmp_path, True, "skip", [])
    st = runner.statuses(con)
    assert ok and st["1"]["open"][0] == "error" and st["2"]["uy"][0] == "dry-ok"


def test_plan_skips_edu_fields_erp_does_not_show():
    """'11 yillik ta'lim' has only Ta'lim turi in ERP: template's Ta'lim shakli / Diplom turi must not be sent."""
    rec = {"erp_id": "1", "ota_talim_turi": "11 yillik ta'lim", "ota_talim_shakli": "Kunduzgi",
           "ota_diplom_turi": "Oddiy diplom", "ota_tashkilot_nomi": "X"}
    _base, edu = runner.plans(rec)["ota"]
    assert [(label, v) for label, _k, v in edu if v] == [("Ta'lim turi", "11 yillik ta'lim")]
    rec["ota_talim_turi"] = "Oliy ta'lim"
    assert {label for label, _k, v in runner.plans(rec)["ota"][1] if v} >= {"Ta'lim shakli", "Diplom turi"}


def test_address_with_empty_fields_is_never_saved(tmp_path, monkeypatch):
    calls, asked = _fake(monkeypatch, ["Viloyat"]), []
    monkeypatch.setattr(erp, "empty_fields", lambda m: ["Mahalla fuqarolar yig‘ini"])
    con, ok = _run(tmp_path, False, "save", asked)
    st = runner.statuses(con)["1"]["uy"]
    assert not asked and "save" not in calls and st[0] == "error" and "Mahalla" in st[1]


def test_incomplete_diploma_is_dropped_and_parent_saved(tmp_path, monkeypatch):
    calls, asked = _fake(monkeypatch, ["Millatlar"]), []
    rec = {"erp_id": "1", "ota_millat": "Oʼzbek", "ota_talim_turi": "11 yillik ta'lim"}
    opened, plans_filled = [], []
    monkeypatch.setattr(erp, "open_parent", lambda page, rel: opened.append(rel) or "modal")
    monkeypatch.setattr(erp, "diploma_root", lambda m: "diploma")
    monkeypatch.setattr(erp, "fill_fields", lambda m, plan: plans_filled.append(m) or ["x"])
    monkeypatch.setattr(erp, "empty_fields", lambda root: ["Tashkilot"] if root == "diploma" else [])
    con = runner.db(tmp_path / "p.sqlite")
    hooks = runner.Hooks(confirm=lambda *a: asked.append(a) or "save")
    runner.fill_queue(None, con, [rec], False, False, hooks)
    assert opened == ["Ota", "Ota"]  # reopened once, without the diploma
    assert plans_filled == ["modal", "diploma", "modal"]
    assert calls == ["close", "save"] and runner.statuses(con)["1"]["ota"][0] == "saved"


def test_silent_reject_retries_parent_without_diploma(tmp_path, monkeypatch):
    calls, asked = _fake(monkeypatch, ["x"]), []
    rec = {"erp_id": "1", "ota_millat": "Oʼzbek", "ota_talim_turi": "Professional Ta'lim"}
    opened, saves = [], []
    monkeypatch.setattr(erp, "open_parent", lambda page, rel: opened.append(rel) or f"modal{len(opened)}")
    monkeypatch.setattr(erp, "diploma_root", lambda m: "diploma")

    def save(m):
        saves.append(m)
        if m == "modal1":
            raise erp.SilentReject("xabarsiz")
    monkeypatch.setattr(erp, "save_modal", save)
    con = runner.db(tmp_path / "p.sqlite")
    runner.fill_queue(None, con, [rec], False, False, runner.Hooks(confirm=lambda *a: asked.append(a) or "save"))
    assert opened == ["Ota", "Ota"] and saves == ["modal1", "modal2"]
    assert runner.statuses(con)["1"]["ota"][0] == "saved"
