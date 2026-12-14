"""Playwright actions on erp.maktab.uz. DOM locators only; never Escape (it closes bootstrap-vue modals)."""
import difflib
import json
import re
from pathlib import Path

from playwright.sync_api import BrowserContext, Error as PWError, Locator, Page, TimeoutError as PWTimeout

BASE = "https://erp.maktab.uz"
PROFILE = Path(__file__).resolve().parent.parent / "data" / "browser_profile"
TIMEOUT = 15_000
FIELD_WAIT_MS = 5_000  # dependent fields (Tashkilot turi after Ta'lim turi) are re-rendered by ERP with a delay
RETRY_PAUSE_MS = 1_500

# Tags every label's control inside root with data-sdm="<label without *>" (same pairing as research extractor).
_TAG_JS = """(root) => {
  const c = s => (s||'').replace(/\\s+/g,' ').trim().replace(/\\s*\\*$/,'');
  const sel = '.v-select, .vselect2, textarea, input:not([type=hidden]):not(.vs__search):not(.vselect2__search)';
  const used = new Set();
  root.querySelectorAll('[data-sdm]').forEach(e => e.removeAttribute('data-sdm'));
  root.querySelectorAll('label').forEach(l => {
    let ctrl = null, p = l.parentElement;
    for (let i = 0; i < 3 && p && !ctrl; i++, p = p.parentElement) ctrl = [...p.querySelectorAll(sel)].find(x => !used.has(x));
    if (ctrl) { used.add(ctrl); if (!ctrl.hasAttribute('data-sdm')) ctrl.setAttribute('data-sdm', c(l.textContent)); }
  });
}"""


class FillError(Exception):
    pass


class DiplomaIncomplete(FillError):
    """ERP silently refuses to save a parent whose diploma block has empty fields."""


class SilentReject(FillError):
    """Saqlash clicked, ERP sent nothing and showed nothing (its own form check failed)."""


SEND_WAIT_MS = 5_000


_EMPTY_JS = """(root) => [...root.querySelectorAll('label')].filter(l => l.offsetParent).flatMap(l => {
  let p = l.parentElement, c = null;
  for (let i = 0; i < 3 && p && !c; i++, p = p.parentElement)
    c = p.querySelector('.v-select, .vselect2, textarea, input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not(.vs__search):not(.vselect2__search)');
  if (!c) return [];
  const v = c.querySelector?.('.vs__selected, .vselect2__single-value')?.innerText
    || c.querySelector?.('input.vselect2__search')?.value || c.value || '';  // vselect2 shows its pick in the input
  return v.trim() ? [] : [l.innerText.replace(/\\s+/g, ' ').replace(/\\s*\\*$/, '').trim()];
})"""


def empty_fields(root: Locator) -> list[str]:
    """Visible fields left empty (checkboxes ignored). ERP shows no message for them: the Saqlash click just does nothing."""
    return root.evaluate(_EMPTY_JS)


def open_browser(pw) -> tuple[BrowserContext, Page]:
    PROFILE.mkdir(parents=True, exist_ok=True)
    ctx = pw.chromium.launch_persistent_context(str(PROFILE), headless=False, viewport={"width": 1400, "height": 900},
        # a minimized/covered window must not slow ERP's lists and tables down (Chrome throttles background pages)
        args=["--disable-background-timer-throttling", "--disable-renderer-backgrounding",
              "--disable-backgrounding-occluded-windows"])
    ctx.set_default_timeout(TIMEOUT)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return ctx, page


def ensure_login(page: Page) -> None:
    """User logs in manually; we only wait. Password never touches this program."""
    page.goto(f"{BASE}/dashboard")
    page.wait_for_load_state("networkidle")
    if "/user/login" in page.url:
        print(">>> Brauzerda ERP ga kiring (login/parol). Kutyapman...")
        # any page after the login form counts: ERP may land on another page than /dashboard (role, first login)
        page.wait_for_url(lambda u: "/user/login" not in u, timeout=0)
        page.wait_for_load_state("networkidle")


def ctrl(root: Locator, label: str) -> Locator:
    loc = root.locator(f'[data-sdm="{label}"]')
    for _ in range(FIELD_WAIT_MS // 250):
        root.evaluate(_TAG_JS)
        if loc.count():
            return loc.first
        root.page.wait_for_timeout(250)
    raise FillError(f"maydon topilmadi: {label}")


def _dismiss(page: Page) -> None:
    """Close open dropdowns without Escape or coordinate clicks: blur + DOM mousedown outside."""
    page.evaluate("document.activeElement && document.activeElement.blur();"
                  "document.body.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}))")


def selected(c: Locator) -> str:
    s = c.locator(".vs__selected")
    return s.first.inner_text().strip() if s.count() else ""


def set_select(root: Locator, label: str, value: str) -> bool:
    """vue-select: returns True if changed. Click (not mousedown) selects.
    Options are matched script-blind: since 2026-12-14 ERP serves dictionaries in Cyrillic whatever lang_code."""
    c = ctrl(root, label)
    if same_text(selected(c), value):
        return False
    c.scroll_into_view_if_needed()
    search = c.locator("input.vs__search")
    try:
        search.click(timeout=7000)
    except PWTimeout:  # seen once live: a leftover open list/overlay; close it and retry once
        _dismiss(root.page)
        c.scroll_into_view_if_needed()
        search.click()
    search.fill("")  # no typed filter: a Latin query hides Cyrillic options
    opts = c.locator("li.vs__dropdown-option")
    shown: list[str] = []
    for _ in range(FIELD_WAIT_MS // 250):  # options may still be loading
        shown = [t.strip() for t in opts.all_inner_texts()]
        hit = pick(shown, value)
        if hit is not None:
            break
        root.page.wait_for_timeout(250)
    else:
        state = " o'chirilgan" if "vs--disabled" in (c.get_attribute("class") or "") else ""
        _dismiss(root.page)
        raise FillError(f"{label}: variant topilmadi '{value}' (ro'yxatda {len(shown)} ta{state}: {', '.join(shown[:6])})")
    opts.nth(hit).click()
    if not same_text(selected(ctrl(root, label)), shown[hit]):
        raise FillError(f"{label}: qiymat o'rnatilmadi")
    return True


def set_text(root: Locator, label: str, value: str) -> bool:
    c = ctrl(root, label)
    if c.input_value() == value:
        return False
    c.fill(value)
    if c.input_value() != value:
        raise FillError(f"{label}: matn o'rnatilmadi")
    return True


def set_phone(root: Locator, label: str, value: str) -> bool:
    digits = re.sub(r"\D", "", value)[-9:]
    c = ctrl(root, label)
    if re.sub(r"\D", "", c.input_value())[-9:] == digits:
        return False
    c.click()
    c.press("Control+a")
    c.press("Backspace")
    c.press_sequentially(digits, delay=30)  # masked input needs real keys
    if re.sub(r"\D", "", c.input_value())[-9:] != digits:
        raise FillError(f"{label}: telefon o'rnatilmadi")
    return True


def remote_value(c: Locator) -> str:
    """vselect2 pick: older ERP had .vselect2__single-value, current one puts it into the search input."""
    single = c.locator(".vselect2__single-value")
    return (single.first.inner_text() if single.count() else c.locator("input.vselect2__search").input_value()).strip()


def set_remote(root: Locator, label: str, value: str) -> bool:
    """vselect2 (Tashkilot nomi): real typing -> debounced server search -> click the matching option.
    ERP renamed most institutions to Cyrillic (2026-12-14) and searches by substring: try Latin, then Cyrillic."""
    c = ctrl(root, label)
    if same_text(remote_value(c), value):
        return False
    page = root.page
    c.scroll_into_view_if_needed()
    c.locator(".vselect2__control").click()
    inp = c.locator("input.vselect2__search")
    opts = c.locator(".vselect2__option")
    near: set[str] = set()
    words = value.split()
    # ERP also fixed typos while renaming ("insudtrial" -> "индустриал"): last try is the first word only, then pick()
    queries = dict.fromkeys([value[:40], to_cyrillic(" ".join(words[:2])), to_cyrillic(words[0])])
    for query in queries:
        inp.fill("")
        try:
            with page.expect_response(lambda r: "GetAllInstitutionOld" in r.url and "Search=" in r.url, timeout=8000):
                inp.press_sequentially(query, delay=40)
        except PWTimeout:
            pass  # same query may be cached; options are checked below anyway
        texts = _settled_texts(opts)
        near |= {t.strip() for t in texts}
        hit = pick(texts, value)
        target = _visible_option(c, [] if hit is None else [opts.nth(hit)])
        if target is not None:
            target.click()
            # ERP keeps several old names per institution and then shows its main one: any pick counts
            for _ in range(FIELD_WAIT_MS // 250):
                if remote_value(c):
                    return True
                page.wait_for_timeout(250)
            raise FillError(f"{label}: tanlanmadi ('{texts[hit].strip()}')")
            return True
    _dismiss(page)
    raise FillError(f"{label}: aniq nom topilmadi. Yaqinlari: {sorted(near)[:8]}")


API = "https://erp-api.maktab.uz/mvdiplom"
_FETCH_JS = """async (u) => { const r = await fetch(u, {credentials: 'include', headers: {accept: 'application/json', lang_code: 'uz_latn'}});
  return [r.status, await r.text()]; }"""
API_PAGE = 1000


def api_get(page: Page, path: str):
    """Read-only GET to erp-api with the browser's auth cookie (must run from an erp.maktab.uz page: CORS)."""
    if not page.url.startswith(BASE) or "/user/login" in page.url:
        ensure_login(page)
    status, text = page.evaluate(_FETCH_JS, f"{API}/{path}")
    if status != 200:
        raise FillError(f"ERP API {path.split('?')[0]}: HTTP {status}")
    return json.loads(text)


def download_institutions(page: Page) -> list[tuple[str, str, int]]:
    """Whole ERP institution registry: (tashkilot_turi, name, institutionid). ~5k rows, <2 s."""
    out = []
    for t in api_get(page, "InstitutionType/GetAll"):
        offset = 0
        while True:
            rows = api_get(page, f"InstitutionOldNames/GetAllInstitutionOld?PageLimit={API_PAGE}&Search="
                                 f"&offset={offset}&institutionTypeId={t['id']}")["rows"]
            out += [(t["institutiontypename"], r["institutionoldname"].strip(), r["institutionid"]) for r in rows]
            if len(rows) < API_PAGE:
                break
            offset += API_PAGE
    return out


def fetch_specialties(page: Page, institution_id: int) -> list[str]:
    return sorted({r["specialityname"].strip() for r in api_get(page, f"Speciality/GetAll?institutionId={institution_id}")})


_CYR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъьэюяқғўҳ",
                ["a", "b", "v", "g", "d", "e", "yo", "j", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t",
                 "u", "f", "x", "ts", "ch", "sh", "sh", "", "", "e", "yu", "ya", "q", "g", "o", "h"]))


def text_key(text: str) -> str:
    """Script-blind comparison key: Uzbek Cyrillic -> Latin, no apostrophes, 'ye'=='e', lowercase, single spaces."""
    t = "".join(_CYR.get(ch, ch) for ch in text.lower())
    t = re.sub("[ʻʼ‘’`ʹ']", "", t).replace("ye", "e").replace("x", "h")
    return " ".join(re.sub(r'[-"«»“”,.]', " ", t).split())


_LAT = [("o‘", "ў"), ("oʻ", "ў"), ("o'", "ў"), ("oʼ", "ў"), ("o`", "ў"), ("g‘", "ғ"), ("gʻ", "ғ"), ("g'", "ғ"),
        ("gʼ", "ғ"), ("g`", "ғ"), ("sh", "ш"), ("ch", "ч"), ("yo", "ё"), ("yu", "ю"), ("ya", "я"), ("ye", "е")]
_LAT1 = dict(zip("abdefghijklmnopqrstuvxyz", "абдефгҳижклмнопқрстувхйз"))


def to_cyrillic(text: str) -> str:
    """Uzbek Latin -> Cyrillic, good enough for ERP's substring search (not for display)."""
    t = re.sub(r"\be", "э", text.lower())
    for a, b in _LAT:
        t = t.replace(a, b)
    return "".join(_LAT1.get(ch, ch) for ch in re.sub("[ʻʼ‘’`']", "", t))


def same_text(a: str, b: str) -> bool:
    return text_key(a) == text_key(b)


NEAR, RIVAL = 0.95, 0.90  # one-letter renames ERP made while converting to Cyrillic ("jihozlari" -> "жиҳозларини")


def pick(options: list[str], value: str) -> int | None:
    """Index of the option equal to value (script-blind); else the only near-identical one; else None."""
    keys = [text_key(o) for o in options]
    want = text_key(value)
    if want in keys:
        return keys.index(want)
    best = {}  # ERP lists repeat names: rate distinct keys only
    for i, k in enumerate(keys):
        best.setdefault(k, (difflib.SequenceMatcher(None, k, want).ratio(), i))
    ratio = sorted(best.values(), reverse=True)
    if ratio and ratio[0][0] >= NEAR and (len(ratio) == 1 or ratio[1][0] < RIVAL):
        return ratio[0][1]
    return None


def _fold(text: str) -> str:
    return re.sub("[ʻʼ‘’`ʹ]", "'", text).lower()


def matches_query(name: str, query: str) -> bool:
    """Every query word occurs in name (apostrophe variants folded)."""
    return all(w in _fold(name) for w in _fold(query).split())


def _settled_texts(opts: Locator) -> list[str]:
    """Option texts once the list stops re-rendering (debounced search answers arrive one after another)."""
    prev = None
    for _ in range(FIELD_WAIT_MS // 500):
        opts.page.wait_for_timeout(500)
        cur = opts.all_inner_texts()
        if cur == prev:
            break
        prev = cur
    return prev or []


def _visible_option(c: Locator, matches) -> Locator | None:
    """Virtual list keeps recycled copies parked off-screen (y≈-9999); take the one inside the list box."""
    if not matches:  # no results -> the list box is not rendered at all; don't wait for it
        return None
    box = c.locator(".vselect2__list").bounding_box(timeout=2000)
    for m in matches:
        b = m.bounding_box(timeout=2000)
        if box and b and box["y"] <= b["y"] < box["y"] + box["height"]:
            return m
    return None


SETTERS = {"select": set_select, "text": set_text, "phone": set_phone, "remote": set_remote}


# ---------- navigation ----------

def _table_rows(page: Page) -> list[tuple[str, str]]:
    heads = [h.strip() for h in page.locator("thead th").all_inner_texts()]
    i_id, i_name = heads.index("ID"), heads.index("To'liq nomlanishi")
    out = []
    for row in page.locator("tbody tr").all():
        cells = [c.strip() for c in row.locator("td").all_inner_texts()]
        if len(cells) > max(i_id, i_name) and cells[i_id].isdigit():
            out.append((cells[i_id], cells[i_name]))
    return out


def unfilled_students(page: Page) -> list[tuple[str, str]]:
    """Read-only: students with unfilled 'Qo'shimcha' via the ERP status filter, all pages."""
    page.goto(f"{BASE}/PersonalInfo/Student")
    page.get_by_role("button", name="Qo‘shimcha ma’lumotlar to‘ldirilmagan").click()
    page.locator("#PageLimitSelect").select_option("100")
    page.wait_for_load_state("networkidle")
    found: dict[str, str] = {}
    seen = set()
    while True:
        rows = _table_rows(page)
        if not rows or rows[0][0] in seen:
            break
        seen.add(rows[0][0])
        found |= dict(rows)
        nxt = page.get_by_role("button", name=re.compile("Keyingi"))
        if not nxt.count() or nxt.is_disabled():
            break
        nxt.click()
        page.wait_for_load_state("networkidle")
    return list(found.items())


def find_students(page: Page, query: str) -> list[tuple[str, str]]:
    """Search the student list like a user does; returns (erp_id, full name)."""
    page.goto(f"{BASE}/PersonalInfo/Student")
    box = page.locator("input.form-control[placeholder='Qidirish']")  # sidebar search has the same placeholder, other class
    box.fill(query)
    with page.expect_response(lambda r: "erp-api" in r.url and r.request.method in ("GET", "POST")):
        page.get_by_role("button", name="Qidirish").click()
    page.wait_for_load_state("networkidle")
    return _table_rows(page)


def open_student(page: Page, erp_id: str) -> None:
    page.goto(f"{BASE}/PersonalInfo/Student/edit/id={erp_id}")
    page.get_by_role("tab", name=re.compile(r"Qarindoshlari")).wait_for()


def open_tab(page: Page, name: str) -> Locator:
    tab = page.get_by_role("tab", name=re.compile(rf"^\s*{re.escape(name)}"))
    tab.click()
    return page.locator(".tab-pane.active")


def modal(page: Page, modal_id: str) -> Locator:
    m = page.locator(f"#{modal_id}.show")
    m.wait_for()
    page.wait_for_load_state("networkidle")
    return m


def close_modal_without_saving(m: Locator) -> None:
    m.get_by_role("button", name="Orqaga").click()
    m.wait_for(state="hidden")


def save_modal(m: Locator) -> None:
    try:
        with m.page.expect_request(lambda r: r.method != "GET" and "erp-api" in r.url, timeout=SEND_WAIT_MS):
            m.get_by_role("button", name="Saqlash").click()
    except PWTimeout:
        close_modal_without_saving(m)
        raise SilentReject("ERP Saqlash'ni qabul qilmadi (xabarsiz)") from None
    try:
        m.wait_for(state="hidden", timeout=20_000)
    except PWTimeout:
        msg = m.page.locator(".toast:visible, .alert-danger:visible, .invalid-feedback:visible, "
                             ".text-danger:visible, .error:visible").all_inner_texts()
        try:  # an open modal would break every next form of this student
            close_modal_without_saving(m)
        except PWError:
            pass
        raise FillError(f"saqlanmadi: {' | '.join(dict.fromkeys(t.strip() for t in msg if t.strip() not in ('', '*')))[:300] or 'sabab noma`lum'}")


# ---------- forms ----------

def open_parent(page: Page, relation: str) -> Locator:
    """Relation cell is Cyrillic ("Ота") since 2026-12-14: rows are matched script-blind."""
    rows = open_tab(page, "Qarindoshlari").locator("tbody tr")
    texts: list[list[str]] = []
    for _ in range(TIMEOUT // 250):  # table is filled by an API call after the tab opens
        texts = [[c.strip() for c in r.locator("td").all_inner_texts()] for r in rows.all()]
        hit = next((i for i, cells in enumerate(texts) if any(same_text(c, relation) for c in cells)), None)
        if hit is not None:
            rows.nth(hit).locator("svg.bi-pencil").click()
            return modal(page, "RelativeFormModal")
        page.wait_for_timeout(250)
    shown = " | ".join(" ".join(" ".join(cells).split())[:60] for cells in texts) or "bo`sh"
    raise FillError(f"{relation} qatori yo'q (Qarindoshlari; jadvalda: {shown})")


def diploma_root(m: Locator) -> Locator:
    """First diploma item (expanded). Adds one via Qo‘shish if the parent has none."""
    heads = m.locator(".diplom-head")
    try:
        if heads.count() == 0:
            m.get_by_role("button", name="Qo‘shish").click()
            heads.first.wait_for()
        body = heads.first.locator("xpath=following-sibling::*[contains(@class,'collapse')][1]")
        if "show" not in (body.get_attribute("class") or ""):
            heads.first.click()
            body.locator(".vselect2").wait_for(state="visible")
        return body
    except PWTimeout as e:
        raise FillError(f"diplom bloki ochilmadi ({str(e).splitlines()[0][:120]})") from e


def fill_fields(root: Locator, plan: list[tuple[str, str, str]]) -> list[str]:
    """plan: (label, kind, value). Returns labels that changed. Empty values are skipped."""
    changed = []
    for label, kind, value in plan:
        if value and _set_with_retry(root, label, kind, value):
            changed.append(label)
    return changed


def _set_with_retry(root: Locator, label: str, kind: str, value: str) -> bool:
    """ERP re-renders dependent fields after a parent select changes (detached element / timeout): retry once.
    Setters re-read the field first, so a retry never sets twice."""
    try:
        return SETTERS[kind](root, label, value)
    except (PWError, FillError):  # FillError too: option list sometimes not loaded yet
        _dismiss(root.page)
        root.page.wait_for_timeout(RETRY_PAUSE_MS)
    try:
        return SETTERS[kind](root, label, value)
    except PWError as e:
        why = next((ln.strip() for ln in str(e).splitlines() if "intercepts" in ln or "not visible" in ln), "")
        kind_ = "timeout" if isinstance(e, PWTimeout) else "sahifa yangilandi"
        raise FillError(f"{label}: {kind_} ({str(e).splitlines()[0][:120]}) {why[:160]}".rstrip()) from e


def open_address(page: Page) -> Locator:
    pane = open_tab(page, "Yashash manzili")
    pencil = pane.locator("tbody svg.bi-pencil")
    if pencil.count():
        pencil.first.click()
    else:
        pane.get_by_role("button", name="Qo‘shish").click()
    return modal(page, "AddModal2")


def open_extra(page: Page) -> Locator:
    page.get_by_role("button", name="O'quvchi kartochkasiga o'tish").click()
    page.wait_for_url(re.compile(r".*/StudentReports/StudentCard.*"))
    page.get_by_role("button", name="Qoʻshimcha maʻlumotlar").click()
    page.locator(".v-select").first.wait_for()
    edit = page.get_by_role("button", name="O‘zgartirish")
    if edit.count():  # already-filled students open in view mode; unfilled ones open editable
        edit.click()
    root = page.locator("body")
    root.locator(".v-select:not(.vs--disabled)").first.wait_for()
    return root


def save_extra(page: Page) -> None:
    btn = page.get_by_role("button", name="Saqlash")
    try:
        btn.wait_for(timeout=5000)  # rendered only when all 19 fields are filled
    except PWTimeout as e:
        raise FillError("Saqlash tugmasi yo'q: barcha 19 maydon to'ldirilishi kerak") from e
    btn.click()
    try:
        btn.wait_for(state="hidden", timeout=20_000)  # ponytail: success = button gone; refine once a real save is observed
    except PWTimeout:
        msg = page.locator(".toast, .alert-danger").all_inner_texts()
        raise FillError(f"saqlanmadi: {' | '.join(msg)[:300] or 'sabab noma`lum'}")


def discard_extra(page: Page) -> None:
    page.reload()  # verified in research: reload drops unsaved edits; no cancel button exists
