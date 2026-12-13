"""Student Data Manager. All data lives in data/sdm.sqlite (no Excel).

  python -m sdm gui                 -> desktop app (students, templates, dictionaries, filling)
  python -m sdm check               -> validate stored questionnaires, no browser
  python -m sdm list                -> add students with unfilled 'Qo'shimcha' from ERP into the local DB
  python -m sdm find <name>...      -> search students in ERP (read-only)
  python -m sdm add <ID> [FIO]      -> add a student to the local DB
  python -m sdm fill --dry-run      -> fill forms, verify, DO NOT save (Orqaga / reload)
  python -m sdm fill [--only ID]    -> fill, ask y/N before every Saqlash, resume-safe
  python -m sdm backup              -> copy of the DB into data/backups
"""
import argparse
import logging
import sys

from . import erp, rules, runner, store
from .runner import DATA, LOGS


def confirm(erp_id: str, what: str, changed: list[str]) -> str:
    print(f"\n  ID {erp_id} · {what}: o'zgargan maydonlar -> {', '.join(changed)}")
    print("  Brauzerda tekshiring. Saqlansinmi? [y/N/s=to'xtatish]: ", end="", flush=True)
    a = sys.stdin.readline().strip().lower()
    return "save" if a in ("y", "ha", "д", "да") else "stop" if a == "s" else "skip"


def _browser(fn):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx, page = erp.open_browser(pw)
        try:
            erp.ensure_login(page)
            return fn(page)
        finally:
            ctx.close()


def cmd_fill(args) -> int:
    con = store.connect()
    recs = store.records(con, [args.only] if args.only else None)
    if not recs:
        print("Bazada o'quvchi yo'q (python -m sdm add / list yoki gui).")
        return 1
    bad = {r["erp_id"]: errs for r in recs if (errs := rules.validate(r))}
    if bad:
        for k, v in bad.items():
            print(f"ID {k}:", *v, sep="\n   - ")
        print("\nAnketadagi xatolarni tuzating (python -m sdm check).")
        return 1
    store.backup(con)
    hooks = runner.Hooks(confirm=confirm, event=print)
    _browser(lambda page: runner.fill_queue(page, con, recs, args.dry_run, args.force, hooks))
    report(con, [r["erp_id"] for r in recs])
    return 0


def report(con, ids) -> None:
    rows = con.execute(f"SELECT erp_id, step, status, msg FROM progress WHERE erp_id IN ({','.join('?' * len(ids))}) ORDER BY erp_id, step", ids).fetchall()
    print("\nNatija:")
    for r in rows:
        print(f"  {r[0]:>10}  {r[1]:<10} {r[2]:<9} {r[3]}")


def cmd_list(_args) -> int:
    con = store.connect()
    found = _browser(erp.unfilled_students)
    added = sum(store.add_student(con, i, fio) for i, fio in found)
    print(f"ERP: {len(found)} ta, bazaga qo'shildi: {added}")
    return 0


def cmd_find(args) -> int:
    def run(page):
        for q in args.query:
            found = erp.find_students(page, q)
            print(f"'{q}': {len(found)} ta")
            for i, name in found:
                print(f"   {i}  {name}")
    _browser(run)
    return 0


def cmd_add(args) -> int:
    con = store.connect()
    print("Qo'shildi" if store.add_student(con, args.erp_id, " ".join(args.fio)) else "Allaqachon bor")
    return 0


def cmd_check(_args) -> int:
    recs = store.records(store.connect())
    n_bad = 0
    for r in recs:
        if errs := rules.validate(r):
            n_bad += 1
            print(f"ID {r['erp_id']}:", *errs, sep="\n   - ")
    print(f"{len(recs)} o'quvchi, xatoli: {n_bad}")
    return 1 if n_bad else 0


def cmd_backup(_args) -> int:
    print(f"Nusxa: {store.backup(store.connect(), force=True)}")
    return 0


def cmd_gui(_args) -> int:
    from .gui import run
    return run()


def main() -> int:
    DATA.mkdir(exist_ok=True)
    LOGS.mkdir(exist_ok=True)
    logging.basicConfig(filename=LOGS / "sdm.log", level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    p = argparse.ArgumentParser(prog="sdm")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("gui", "check", "list", "backup"):
        sub.add_parser(name)
    sub.add_parser("find").add_argument("query", nargs="+", help="ism/familiya")
    a = sub.add_parser("add")
    a.add_argument("erp_id")
    a.add_argument("fio", nargs="*")
    f = sub.add_parser("fill")
    f.add_argument("--dry-run", action="store_true", help="to'ldirish va tekshirish, saqlamaslik")
    f.add_argument("--only", help="faqat bitta ERP ID")
    f.add_argument("--force", action="store_true", help="saqlanganlarni ham qayta ishlash")
    args = p.parse_args()
    cmds = {"gui": cmd_gui, "check": cmd_check, "list": cmd_list, "find": cmd_find, "add": cmd_add,
            "fill": cmd_fill, "backup": cmd_backup}
    return cmds[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
