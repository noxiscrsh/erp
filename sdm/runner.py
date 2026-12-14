"""Fill pipeline shared by CLI and GUI. UI talks to it only through Hooks."""
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import erp
from .fields import ADDRESS, EDU_SUFFIXES, EXTRA, PARENT, edu_rules

ROOT = Path(__file__).resolve().parent.parent
DATA, LOGS = ROOT / "data", ROOT / "logs"
DB = DATA / "sdm.sqlite"  # shared with store.py
STEPS = ("ota", "ona", "uy", "qoshimcha")
STEP_TITLES = {"open": "Ochish", "ota": "Ota", "ona": "Ona", "uy": "Yashash manzili", "qoshimcha": "Qoʻshimcha maʻlumotlar"}
DONE = ("saved", "unchanged")
log = logging.getLogger("sdm")


class Stop(Exception):
    """User asked to stop; raised only at safe points (form closed without saving)."""


def _noop(*_a):
    return None


@dataclass
class Hooks:
    confirm: Callable[[str, str, list[str]], str]  # (erp_id, form title, changed labels) -> 'save' | 'skip' | 'stop'
    event: Callable[[str], None] = _noop  # human log line: ids + labels only, never field values
    step: Callable[[str, str], None] = _noop  # (erp_id, step) currently in work
    marked: Callable[[str, str, str, str], None] = _noop  # (erp_id, step, status, msg)
    should_stop: Callable[[], bool] = lambda: False


def db(path: Path | None = None) -> sqlite3.Connection:
    path = path or DB
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    con.execute("CREATE TABLE IF NOT EXISTS progress(erp_id TEXT, step TEXT, status TEXT, msg TEXT, ts TEXT, PRIMARY KEY(erp_id, step))")
    return con


def statuses(con) -> dict[str, dict[str, tuple[str, str]]]:
    out: dict[str, dict[str, tuple[str, str]]] = {}
    for erp_id, step, status, msg in con.execute("SELECT erp_id, step, status, msg FROM progress"):
        out.setdefault(erp_id, {})[step] = (status, msg)
    return out


def mark(con, hooks: Hooks, erp_id: str, step: str, status: str, msg: str = "") -> None:
    con.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?)", (erp_id, step, status, msg, datetime.now().isoformat(timespec="seconds")))
    con.commit()  # committed per step: a crash loses at most the form in progress (which was not saved)
    log.info("id=%s step=%s status=%s %s", erp_id, step, status, msg)  # no names/PINFL/phones: id + labels only
    hooks.event(f"ID {erp_id} · {STEP_TITLES.get(step, step)}: {status} {msg}".rstrip())
    hooks.marked(erp_id, step, status, msg)


def done(con, erp_id: str, step: str) -> bool:
    r = con.execute("SELECT status FROM progress WHERE erp_id=? AND step=?", (erp_id, step)).fetchone()
    return bool(r) and r[0] in DONE


def _edu_shown(rule: dict | None, suffix: str) -> bool:
    """ERP hides a field whose option list is empty for this Ta'lim turi; no Tashkilot turi → no nomi/mutaxassisligi."""
    if rule is None or suffix == "talim_turi":
        return True
    return bool(rule.get("tashkilot_turi" if suffix in ("tashkilot_nomi", "mutaxassisligi") else suffix, True))


def plans(rec: dict) -> dict:
    """step -> field plan; steps with no values at all are absent."""
    out = {}
    for rel in ("ota", "ona"):
        base = [(label, kind, rec.get(f"{rel}_{s}", "")) for s, label, kind in PARENT if s not in EDU_SUFFIXES]
        rule = edu_rules().get(rec.get(f"{rel}_talim_turi", ""))
        edu = [(label, kind, rec.get(f"{rel}_{s}", "") if _edu_shown(rule, s) else "")
               for s, label, kind in PARENT if s in EDU_SUFFIXES]
        if any(v for *_, v in base + edu):
            out[rel] = (base, edu)
    addr = [(label, kind, rec.get(f"uy_{s}", "")) for s, label, kind in ADDRESS]
    if any(v for *_, v in addr):
        out["uy"] = addr
    extra = [(label, "text" if s == "bolalar_soni" else "select", rec.get(f"q_{s}", "")) for s, label in EXTRA]
    if any(v for *_, v in extra):
        out["qoshimcha"] = extra
    return out


def _finish(con, hooks, erp_id, step, changed, dry, save, discard) -> None:
    """Dry-run and 'nothing changed' never reach confirm(); otherwise the user decides per form."""
    if dry or not changed:
        discard()
        mark(con, hooks, erp_id, step, "dry-ok" if dry else "unchanged", f"{len(changed)} maydon")
        return
    hooks.event(f"ID {erp_id} · {STEP_TITLES[step]}: tekshirildi, tasdiq kutilmoqda ({len(changed)} maydon)")
    answer = hooks.confirm(erp_id, STEP_TITLES[step], changed)
    if answer == "save":
        save()
        mark(con, hooks, erp_id, step, "saved", f"{len(changed)} maydon")
        return
    discard()
    mark(con, hooks, erp_id, step, "skipped", "to'xtatildi" if answer == "stop" else "foydalanuvchi rad etdi")
    if answer == "stop":
        raise Stop()


def _modal_step(page, con, hooks, erp_id, step, opener, filler, dry) -> None:
    m = opener()
    hooks.event(f"ID {erp_id} · {STEP_TITLES[step]}: forma ochildi, to'ldirilmoqda")
    try:
        changed = filler(m)  # every setter re-reads the field and verifies the value
    except Exception:
        erp.close_modal_without_saving(m)
        raise
    _finish(con, hooks, erp_id, step, changed, dry, lambda: erp.save_modal(m), lambda: erp.close_modal_without_saving(m))


def _extra_step(page, con, hooks, erp_id, plan, dry) -> None:
    root = erp.open_extra(page)
    hooks.event(f"ID {erp_id} · {STEP_TITLES['qoshimcha']}: forma ochildi, to'ldirilmoqda")
    try:
        changed = erp.fill_fields(root, plan)
    except Exception:
        erp.discard_extra(page)
        raise
    _finish(con, hooks, erp_id, "qoshimcha", changed, dry, lambda: erp.save_extra(page), lambda: erp.discard_extra(page))


def _err(e: Exception) -> str:
    return str(e) if isinstance(e, erp.FillError) else f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}"


def _fill_parent(base, edu):
    def fill(m):
        changed = erp.fill_fields(m, base)
        if any(v for *_, v in edu):
            root = erp.diploma_root(m)
            changed += erp.fill_fields(root, edu)
            if missing := erp.empty_fields(root):
                raise erp.DiplomaIncomplete(", ".join(missing))
        return changed
    return fill


def _parent_step(page, con, hooks, erp_id, step, base, edu, dry) -> None:
    """ERP (since 2026-12-14) wants e.g. school region/name/certificate type for '11 yillik ta'lim'. The questionnaire
    lacks them -> the diploma would block the whole save: reopen and save the parent without touching the diploma."""
    opener = lambda: erp.open_parent(page, STEP_TITLES[step])  # noqa: E731
    try:
        _modal_step(page, con, hooks, erp_id, step, opener, _fill_parent(base, edu), dry)
    except (erp.DiplomaIncomplete, erp.SilentReject) as e:
        if not any(v for *_, v in edu):
            raise
        why = f"anketada yo'q: {e}" if isinstance(e, erp.DiplomaIncomplete) else str(e)
        hooks.event(f"ID {erp_id} · {STEP_TITLES[step]}: diplom o'tkazib yuborildi, {why}")
        _modal_step(page, con, hooks, erp_id, step, opener, _fill_parent(base, []), dry)


def _fill_address(plan):
    def fill(m):
        changed = erp.fill_fields(m, plan)
        if missing := erp.empty_fields(m):  # ERP would just ignore the Saqlash click
            raise erp.FillError(f"anketada yo'q: {', '.join(missing)}")
        return changed
    return fill


def process(page, con, rec: dict, dry: bool, force: bool, hooks: Hooks) -> None:
    """One student. A failing form is recorded and the next form still runs."""
    erp_id = rec["erp_id"]
    todo = {s: p for s, p in plans(rec).items() if force or not done(con, erp_id, s)}
    if not todo:
        hooks.event(f"ID {erp_id}: hammasi allaqachon saqlangan — o'tkazildi")
        return
    hooks.step(erp_id, "open")
    hooks.event(f"ID {erp_id}: o'quvchi sahifasi ochilmoqda")
    erp.open_student(page, erp_id)
    for step in STEPS:
        if step not in todo:
            continue
        if hooks.should_stop():
            raise Stop()
        hooks.step(erp_id, step)
        plan = todo[step]
        try:
            if step in ("ota", "ona"):
                _parent_step(page, con, hooks, erp_id, step, *plan, dry)
            elif step == "uy":
                _modal_step(page, con, hooks, erp_id, step, lambda: erp.open_address(page), _fill_address(plan), dry)
            else:
                _extra_step(page, con, hooks, erp_id, plan, dry)
        except Stop:
            raise
        except Exception as e:  # timeouts etc.: record and continue with next form
            mark(con, hooks, erp_id, step, "error", _err(e))


def fill_queue(page, con, recs: list[dict], dry: bool, force: bool, hooks: Hooks,
               progress: Callable[[int, int], None] = _noop) -> bool:
    """Students one by one; one student's failure never stops the queue. Returns False if stopped."""
    for i, rec in enumerate(recs):
        progress(i, len(recs))
        if hooks.should_stop():
            hooks.event("To'xtatildi (keyingi o'quvchidan oldin)")
            return False
        hooks.event(f"[{i + 1}/{len(recs)}] ID {rec['erp_id']}: boshlandi")
        try:
            process(page, con, rec, dry, force, hooks)
        except Stop:
            hooks.event(f"To'xtatildi: ID {rec['erp_id']} (forma saqlanmasdan yopildi)")
            return False
        except Exception as e:
            mark(con, hooks, rec["erp_id"], "open", "error", _err(e))
    progress(len(recs), len(recs))
    return True
