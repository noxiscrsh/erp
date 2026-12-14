"""Playwright actions on erp.maktab.uz. DOM locators only; never Escape (it closes bootstrap-vue modals)."""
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


def _exact(text: str) -> re.Pattern:
    return re.compile(rf"^\s*{re.escape(text)}\s*$")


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
    """vue-select: returns True if changed. Click (not mousedown) selects."""
    c = ctrl(root, label)
    if selected(c) == value:
        return False
    c.scroll_into_view_if_needed()
    search = c.locator("input.vs__search")
    try:
        search.click(timeout=7000)
    except PWTimeout:  # seen once live: a leftover open list/overlay; close it and retry once
        _dismiss(root.page)
        c.scroll_into_view_if_needed()
        search.click()
    search.fill(value)  # client-side filter
    opt = c.locator("li.vs__dropdown-option").filter(has_text=_exact(value))
    try:
        opt.first.click(timeout=5000)
    except PWTimeout:
        search.fill("")  # unfiltered list: tells "not loaded / disabled" from "spelled differently"
        root.page.wait_for_timeout(500)
        shown = [t.strip() for t in c.locator("li.vs__dropdown-option").all_inner_texts()]
        state = " o'chirilgan" if "vs--disabled" in (c.get_attribute("class") or "") else ""
        _dismiss(root.page)
        raise FillError(f"{label}: variant topilmadi '{value}' (ro'yxatda {len(shown)} ta{state}: {', '.join(shown[:6])})")
    if selected(ctrl(root, label)) != value:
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


def set_remote(root: Locator, label: str, value: str) -> bool:
    """vselect2 (Tashkilot nomi): real typing -> debounced server search -> click exact option."""
    c = ctrl(root, label)
    shown = c.locator(".vselect2__single-value")
    if shown.count() and shown.inner_text().strip() == value:
        return False
    page = root.page
    c.scroll_into_view_if_needed()
    c.locator(".vselect2__control").click()
    inp = c.locator("input.vselect2__search")
    inp.fill("")
    query = value[:40]
    try:
        with page.expect_response(lambda r: "GetAllInstitutionOld" in r.url and "Search=" in r.url, timeout=8000):
            inp.press_sequentially(query, delay=40)
    except PWTimeout:
        pass  # same query may be cached; options are checked below anyway
    opts = c.locator(".vselect2__option")
    opts.first.wait_for(timeout=8000)
    target = _visible_option(c, opts.filter(has_text=_exact(value)))
    if target is None:
        near = sorted({t.strip() for t in opts.all_inner_texts()})[:8]
        _dismiss(page)
        raise FillError(f"{label}: aniq nom topilmadi. Yaqinlari: {near}")
    target.click()
    page.wait_for_timeout(300)  # ponytail: specialty list loads after pick; next set_select waits on its own option
    if shown.count() and shown.inner_text().strip() != value:
        raise FillError(f"{label}: tanlanmadi")
    return True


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


def _fold(text: str) -> str:
    return re.sub("[ʻʼ‘’`ʹ]", "'", text).lower()


def matches_query(name: str, query: str) -> bool:
    """Every query word occurs in name (apostrophe variants folded)."""
    return all(w in _fold(name) for w in _fold(query).split())


def _visible_option(c: Locator, matches: Locator) -> Locator | None:
    """Virtual list keeps recycled copies parked off-screen (y≈-9999); take the one inside the list box."""
    box = c.locator(".vselect2__list").bounding_box()
    for i in range(matches.count()):
        b = matches.nth(i).bounding_box()
        if box and b and box["y"] <= b["y"] < box["y"] + box["height"]:
            return matches.nth(i)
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
    m.get_by_role("button", name="Saqlash").click()
    try:
        m.wait_for(state="hidden", timeout=20_000)
    except PWTimeout:
        msg = m.page.locator(".toast:visible, .alert-danger:visible, .invalid-feedback:visible, "
                             ".text-danger:visible, .error:visible").all_inner_texts()
        try:  # an open modal would break every next form of this student
            close_modal_without_saving(m)
        except PWError:
            pass
        raise FillError(f"saqlanmadi: {' | '.join(dict.fromkeys(t.strip() for t in msg if t.strip()))[:300] or 'sabab noma`lum'}")


# ---------- forms ----------

_CYRILLIC = {"Ota": "Ота", "Ona": "Она"}


def open_parent(page: Page, relation: str) -> Locator:
    pane = open_tab(page, "Qarindoshlari")
    # ERP stores the relation as typed on import: some students have Cyrillic "Ота"/"Она"
    names = [relation, _CYRILLIC[relation]]
    rel = re.compile(rf"^\s*({'|'.join(map(re.escape, names))})\s*$")
    row = pane.locator("tbody tr").filter(has=page.locator("td", has_text=rel))
    try:
        row.first.wait_for()
    except PWTimeout as e:
        rows = [" ".join(t.split())[:60] for t in pane.locator("tbody tr").all_inner_texts()]
        raise FillError(f"{relation} qatori yo'q (Qarindoshlari; jadvalda: {' | '.join(rows) or 'bo`sh'})") from e
    row.first.locator("svg.bi-pencil").click()
    return modal(page, "RelativeFormModal")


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
