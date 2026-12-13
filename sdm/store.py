"""Local SQLite storage: dictionaries, templates, students. Replaces the Excel workbook.

Value keys are the same flat keys runner.py uses (ota_millat, uy_mahalla, q_til, ...).
Extra list entries (2nd address, 2nd diploma) use '<group>#<n>_<suffix>', e.g. 'uy#2_mahalla', 'ota#2_talim_turi'.
"""
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from .fields import RESEARCH, columns, options
from .runner import DATA

DB = DATA / "sdm.sqlite"
OLD_PROGRESS = DATA / "progress.sqlite"
BACKUPS = DATA / "backups"
KEEP_BACKUPS = 30
DEFAULT_TEMPLATE = "Основной"
VILOYAT, TUMAN, DAVLAT = "Toshkent viloyati", "Chirchiq shahri", "O‘ZBEKISTON"

# Short nationality list: Russian label -> exact ERP 'Millatlar' option (verified in research JSON).
NATIONALITIES = [("Узбек", "Oʼzbek"), ("Русский", "Rus"), ("Татарин", "Tatar"), ("Казах", "Qozoq"), ("Кыргыз", "Qirg'iz")]
# Latin/Cyrillic duplicates in ERP (exact names). Separate ERP records -> both kept, only linked.
MAHALLA_PAIRS = [("Zahiriddin Muhammad Bobur MFY", "Бобур"), ("Hamza Hakimzoda Niyoziy MFY", "Хамза МФЙ"),
                 ("M. ULUG'BEK mahalla fuqarolar yig'ini", "М.Улуғбек")]

SCHEMA = """
CREATE TABLE IF NOT EXISTS nationality(erp_value TEXT PRIMARY KEY, label TEXT NOT NULL, sort INTEGER, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS tuman(id INTEGER PRIMARY KEY, viloyat TEXT NOT NULL, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS mahalla(erp_label TEXT PRIMARY KEY, tuman_id INTEGER NOT NULL REFERENCES tuman(id),
    name TEXT NOT NULL, code TEXT, script TEXT, pair_label TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS template(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, is_default INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS template_value(template_id INTEGER REFERENCES template(id) ON DELETE CASCADE,
    key TEXT, value TEXT, PRIMARY KEY(template_id, key));
CREATE TABLE IF NOT EXISTS student(erp_id TEXT PRIMARY KEY, fio TEXT, template_id INTEGER REFERENCES template(id), created TEXT);
CREATE TABLE IF NOT EXISTS student_value(erp_id TEXT REFERENCES student(erp_id) ON DELETE CASCADE,
    key TEXT, value TEXT, PRIMARY KEY(erp_id, key));
CREATE TABLE IF NOT EXISTS institution(name TEXT, tashkilot_turi TEXT, inst_id INTEGER, PRIMARY KEY(name, tashkilot_turi));
CREATE TABLE IF NOT EXISTS specialty(institution TEXT, name TEXT, PRIMARY KEY(institution, name));
CREATE TABLE IF NOT EXISTS progress(erp_id TEXT, step TEXT, status TEXT, msg TEXT, ts TEXT, PRIMARY KEY(erp_id, step));
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or DB  # resolved at call time (tests patch DB)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    if "inst_id" not in {r[1] for r in con.execute("PRAGMA table_info(institution)")}:
        con.execute("ALTER TABLE institution ADD COLUMN inst_id INTEGER")  # pre-API databases
    if not con.execute("SELECT 1 FROM tuman").fetchone():
        _seed(con)
        if path == DB:
            _migrate_progress(con)
    return con


# ---------------- seed / migration ----------------

def _script(name: str) -> str:
    return "кир" if re.search("[А-Яа-яЁёЎўҚқҒғҲҳ]", name) else "лат"


def _seed(con) -> None:
    addr = json.loads((RESEARCH / "address_fields.json").read_text(encoding="utf-8"))["values"]
    tid = con.execute("INSERT INTO tuman(viloyat, name) VALUES(?,?)", (addr["viloyat"], addr["tuman"])).lastrowid
    by_name = {m["name"]: m["label"] for m in addr["mahallalar"]}
    pairs = {}
    for a, b in MAHALLA_PAIRS:
        if a in by_name and b in by_name:
            pairs[by_name[a]], pairs[by_name[b]] = by_name[b], by_name[a]
    for m in addr["mahallalar"]:
        con.execute("INSERT INTO mahalla VALUES(?,?,?,?,?,?,1)",
                    (m["label"], tid, m["name"], m["code"], _script(m["name"]), pairs.get(m["label"])))
    con.executemany("INSERT INTO nationality VALUES(?,?,?,1)", [(v, ru, i) for i, (ru, v) in enumerate(NATIONALITIES)])
    t = con.execute("INSERT INTO template(name, is_default) VALUES(?,1)", (DEFAULT_TEMPLATE,)).lastrowid
    defaults = {"uy_viloyat": VILOYAT, "uy_tuman": TUMAN}
    for p in ("ota", "ona"):
        defaults |= {f"{p}_davlat": DAVLAT, f"{p}_viloyat": VILOYAT, f"{p}_tuman": TUMAN}
    con.executemany("INSERT INTO template_value VALUES(?,?,?)", [(t, k, v) for k, v in defaults.items()])
    con.commit()


def _migrate_progress(con) -> None:
    """Copy statuses from the old progress.sqlite once. The old file is left untouched."""
    if not OLD_PROGRESS.exists() or con.execute("SELECT 1 FROM progress").fetchone():
        return
    old = sqlite3.connect(OLD_PROGRESS)
    rows = old.execute("SELECT erp_id, step, status, msg, ts FROM progress").fetchall()
    old.close()
    con.executemany("INSERT OR IGNORE INTO progress VALUES(?,?,?,?,?)", rows)
    con.commit()


# ---------------- dictionaries ----------------

def nationalities(con, active_only: bool = True) -> list[tuple[str, str, int]]:
    """(erp_value, label, active)"""
    q = "SELECT erp_value, label, active FROM nationality" + (" WHERE active=1" if active_only else "") + " ORDER BY sort, label"
    return con.execute(q).fetchall()


def add_nationality(con, erp_value: str, label: str) -> None:
    if erp_value not in options()["ota_millat"]:
        raise ValueError("Такого значения нет в списке ERP")  # only values ERP accepts
    n = con.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM nationality").fetchone()[0]
    con.execute("INSERT OR REPLACE INTO nationality VALUES(?,?,?,1)", (erp_value, label.strip() or erp_value, n))
    con.commit()


def set_active(con, table: str, key: str, active: bool) -> None:
    col = {"nationality": "erp_value", "mahalla": "erp_label"}[table]
    con.execute(f"UPDATE {table} SET active=? WHERE {col}=?", (int(active), key))
    con.commit()


def tumans(con) -> list[tuple[int, str, str]]:
    return con.execute("SELECT id, viloyat, name FROM tuman ORDER BY name").fetchall()


def mahallas(con, tuman: str | None = None, active_only: bool = True) -> list[dict]:
    q = ("SELECT m.erp_label, m.name, m.code, m.script, m.pair_label, m.active, t.name FROM mahalla m "
         "JOIN tuman t ON t.id = m.tuman_id WHERE 1=1")
    args: list = []
    if tuman:
        q += " AND t.name = ?"
        args.append(tuman)
    if active_only:
        q += " AND m.active = 1"
    rows = con.execute(q + " ORDER BY m.script DESC, m.name", args).fetchall()
    return [dict(zip(("erp_label", "name", "code", "script", "pair", "active", "tuman"), r)) for r in rows]


def mahalla_title(m: dict) -> str:
    pair = "  ⇄ есть вариант на другом алфавите" if m["pair"] else ""
    return f"{m['name']}  ({m['script']}, код {m['code']}){pair}"


# ---------------- institutions / specialties (filled from read-only ERP lookups) ----------------

def replace_institutions(con, rows: list[tuple[str, str, int]]) -> None:
    """Full ERP registry (tashkilot_turi, name, inst_id) replaces the old one; cached specialties are dropped too."""
    with con:
        con.execute("DELETE FROM institution")
        con.execute("DELETE FROM specialty")
        con.executemany("INSERT OR IGNORE INTO institution(tashkilot_turi, name, inst_id) VALUES(?,?,?)", rows)


def institutions(con, tashkilot_turi: str) -> list[str]:
    return [r[0] for r in con.execute("SELECT name FROM institution WHERE tashkilot_turi=? ORDER BY name", (tashkilot_turi,))]


def institution_id(con, tashkilot_turi: str, name: str) -> int | None:
    r = con.execute("SELECT inst_id FROM institution WHERE tashkilot_turi=? AND name=?", (tashkilot_turi, name)).fetchone()
    return r[0] if r else None


def institutions_count(con) -> int:
    return con.execute("SELECT COUNT(*) FROM institution WHERE inst_id IS NOT NULL").fetchone()[0]


def save_specialties(con, institution: str, names: list[str]) -> None:
    con.executemany("INSERT OR IGNORE INTO specialty VALUES(?,?)", [(institution, n) for n in names])
    con.commit()


def specialties(con, institution: str) -> list[str]:
    return [r[0] for r in con.execute("SELECT name FROM specialty WHERE institution=? ORDER BY name", (institution,))]


# ---------------- templates ----------------

def templates(con) -> list[tuple[int, str, int]]:
    return con.execute("SELECT id, name, is_default FROM template ORDER BY is_default DESC, name").fetchall()


def default_template(con) -> int:
    return con.execute("SELECT id FROM template WHERE is_default=1").fetchone()[0]


def template_values(con, tid: int) -> dict[str, str]:
    return dict(con.execute("SELECT key, value FROM template_value WHERE template_id=?", (tid,)).fetchall())


def save_template(con, tid: int | None, name: str, values: dict[str, str]) -> int:
    name = name.strip()
    if not name:
        raise ValueError("Пустое имя шаблона")
    if tid is None:
        tid = con.execute("INSERT INTO template(name) VALUES(?)", (name,)).lastrowid
    else:
        con.execute("UPDATE template SET name=? WHERE id=?", (name, tid))
    _replace_values(con, "template_value", "template_id", tid, values)
    return tid


def set_default_template(con, tid: int) -> None:
    con.execute("UPDATE template SET is_default = (id = ?)", (tid,))
    con.commit()


def delete_template(con, tid: int) -> None:
    if con.execute("SELECT is_default FROM template WHERE id=?", (tid,)).fetchone()[0]:
        raise ValueError("Основной шаблон удалить нельзя")
    n = con.execute("SELECT COUNT(*) FROM student WHERE template_id=?", (tid,)).fetchone()[0]
    if n:
        raise ValueError(f"Шаблон используют учеников: {n}")
    con.execute("DELETE FROM template WHERE id=?", (tid,))
    con.commit()


def _replace_values(con, table: str, id_col: str, ident, values: dict[str, str]) -> None:
    with con:  # one transaction: never leaves a half-written questionnaire
        con.execute(f"DELETE FROM {table} WHERE {id_col}=?", (ident,))
        con.executemany(f"INSERT INTO {table} VALUES(?,?,?)",
                        [(ident, k, v.strip()) for k, v in values.items() if v and v.strip()])


# ---------------- students ----------------

def students(con) -> list[tuple[str, str, int | None]]:
    return con.execute("SELECT erp_id, fio, template_id FROM student ORDER BY fio, erp_id").fetchall()


def add_student(con, erp_id: str, fio: str = "", template_id: int | None = None) -> bool:
    erp_id = erp_id.strip()
    if not erp_id.isdigit():
        raise ValueError("ERP ID должен состоять из цифр")
    cur = con.execute("INSERT OR IGNORE INTO student VALUES(?,?,?,?)",
                      (erp_id, fio.strip(), template_id, datetime.now().isoformat(timespec="seconds")))
    con.commit()
    return cur.rowcount == 1


def update_student(con, erp_id: str, fio: str, template_id: int | None, values: dict[str, str]) -> None:
    con.execute("UPDATE student SET fio=?, template_id=? WHERE erp_id=?", (fio.strip(), template_id, erp_id))
    _replace_values(con, "student_value", "erp_id", erp_id, values)


def student_values(con, erp_id: str) -> dict[str, str]:
    return dict(con.execute("SELECT key, value FROM student_value WHERE erp_id=?", (erp_id,)).fetchall())


def delete_student(con, erp_id: str) -> None:
    con.execute("DELETE FROM student WHERE erp_id=?", (erp_id,))
    con.commit()


def inherited(con, template_id: int | None) -> dict[str, str]:
    """What a student gets for an empty field: own template over the default template."""
    dflt = default_template(con)
    base = template_values(con, dflt)
    if template_id and template_id != dflt:
        base |= template_values(con, template_id)
    return base


def record(con, erp_id: str) -> dict:
    """Merged questionnaire for runner.py: student value > its template > default template."""
    fio, tid = con.execute("SELECT fio, template_id FROM student WHERE erp_id=?", (erp_id,)).fetchone()
    merged = inherited(con, tid) | student_values(con, erp_id)
    rec = {k: merged.get(k, "") for k, _ in columns()}
    rec |= {k: v for k, v in merged.items() if "#" in k}  # extra list entries: stored, not yet automated
    name = con.execute("SELECT name FROM template WHERE id=?", (tid or default_template(con),)).fetchone()[0]
    return rec | {"erp_id": erp_id, "fio": fio or "", "shablon": name}


def records(con, ids: list[str] | None = None) -> list[dict]:
    return [record(con, i) for i, *_ in students(con) if ids is None or i in ids]


# ---------------- backup ----------------

def backup(con, force: bool = False) -> Path | None:
    """Consistent copy of the whole DB into data/backups (sqlite backup API). Auto: once a day."""
    BACKUPS.mkdir(parents=True, exist_ok=True)
    if not force and any(BACKUPS.glob(f"sdm-{datetime.now():%Y%m%d}-*.sqlite")):
        return None
    dst = BACKUPS / f"sdm-{datetime.now():%Y%m%d-%H%M%S}.sqlite"
    out = sqlite3.connect(dst)
    con.backup(out)
    out.close()
    for old in sorted(BACKUPS.glob("sdm-*.sqlite"))[:-KEEP_BACKUPS]:
        old.unlink()
    return dst
