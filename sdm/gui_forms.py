"""Questionnaire editor (students + templates), Templates tab, Dictionaries tab. Data via sdm.store only."""
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea,
                               QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget, QCompleter)

from . import rules, store
from .fields import ADDRESS, EDU_SUFFIXES, EXTRA, PARENT, edu_rules, options

PARENT_BASE = [f for f in PARENT if f[0] not in EDU_SUFFIXES]
PARENT_EDU = [f for f in PARENT if f[0] in EDU_SUFFIXES]
EXTRA_FIELDS = [(s, label, "text" if s == "bolalar_soni" else "select") for s, label in EXTRA]
FREE_TEXT = {"text", "phone", "remote"}
LOOKUP_BTN = {"tashkilot_nomi": "Найти в ERP…", "mutaxassisligi": "Выбрать из ERP…"}
HINT = {"tashkilot_nomi": "▼ список учреждений или начните вводить название", "mutaxassisligi": "▼ список специальностей выбранного учреждения",
        "telefon": "+998 XX XXX XX XX", "manzil": "улица, дом, квартира"}


class ListCombo(QComboBox):
    """Editable dropdown like on the ERP site: scroll and pick, or type to filter. Empty list → on_empty loads it."""

    def __init__(self, on_empty):
        super().__init__()
        self.on_empty = on_empty
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setMaxVisibleItems(25)
        self.setMinimumContentsLength(30)
        self.completer().setFilterMode(Qt.MatchContains)
        self.completer().setCompletionMode(QCompleter.PopupCompletion)

    def showPopup(self) -> None:
        if self.count():
            super().showPopup()
        else:
            self.on_empty()


def text_of(w: QWidget) -> str:
    if isinstance(w, QLineEdit):
        return w.text()
    return w.currentText() if w.isEditable() else (w.currentData() or "")


def key(prefix: str, n: int, suffix: str) -> str:
    return f"{prefix}_{suffix}" if n == 1 else f"{prefix}#{n}_{suffix}"


class Group(QGroupBox):
    """A block of fields. listable=True: several entries (2nd address / 2nd diploma), entry 1 uses plain keys."""

    def __init__(self, editor: "FormEditor", title: str, prefix: str, fields: list, listable: bool):
        super().__init__(title)
        self.ed, self.prefix, self.fields = editor, prefix, fields
        self.listable = listable and editor.list_entries
        self.n, self.extra_count = 1, 1
        self.loading = False
        lay = QVBoxLayout(self)
        if self.listable:
            bar = QHBoxLayout()
            self.entry = QComboBox()
            self.entry.currentIndexChanged.connect(self._switch)
            add, rm = QPushButton("Добавить запись"), QPushButton("Удалить запись")
            add.clicked.connect(self._add)
            rm.clicked.connect(self._remove)
            bar.addWidget(QLabel("Запись:"))
            bar.addWidget(self.entry)
            bar.addWidget(add)
            bar.addWidget(rm)
            bar.addStretch(1)
            lay.addLayout(bar)
            note = QLabel("Записи 2 и далее хранятся в приложении; в ERP пока заполняется только запись 1.")
            note.setObjectName("muted")
            note.setWordWrap(True)
            lay.addWidget(note)
        form = QFormLayout()
        self.btn: dict[str, QPushButton] = {}
        self.w: dict[str, QWidget] = {}
        for suffix, label, kind in fields:
            if suffix in LOOKUP_BTN:
                w = ListCombo(lambda s=suffix: self._open_list(s))
                w.lineEdit().textEdited.connect(self._edited)
                w.activated.connect(self._edited)
                if suffix == "tashkilot_nomi":  # specialty list follows the institution
                    w.lineEdit().textEdited.connect(lambda _t: self._refresh_completers())
                    w.activated.connect(lambda _i: self._refresh_completers())
            elif kind in FREE_TEXT:
                w = QLineEdit()
                w.textEdited.connect(self._edited)
            else:
                w = QComboBox()
                w.setMinimumContentsLength(30)
                w.currentIndexChanged.connect(lambda _=0, s=suffix: self._changed(s))
            self.w[suffix] = w
            if suffix in LOOKUP_BTN and editor.lookup:
                row = QHBoxLayout()
                row.addWidget(w, 1)
                b = QPushButton(LOOKUP_BTN[suffix])
                b.clicked.connect(self._find_institution if suffix == "tashkilot_nomi" else self._pick_specialty)
                self.btn[suffix] = b
                row.addWidget(b)
                form.addRow(label, row)
            else:
                form.addRow(label, w)
        lay.addLayout(form)

    # ---- entries
    def count(self) -> int:
        ns = [int(k.split("#", 1)[1].split("_", 1)[0]) for k in self.ed.own if k.startswith(f"{self.prefix}#")
              and k.split("_", 1)[1] in {f[0] for f in self.fields}]
        return max([1, self.extra_count, *ns])

    def _refresh_entries(self) -> None:
        self.loading = True
        self.entry.clear()
        self.entry.addItems([str(i) for i in range(1, self.count() + 1)])
        self.entry.setCurrentIndex(self.n - 1)
        self.loading = False

    def _switch(self, idx: int) -> None:
        if self.loading or idx < 0:
            return
        self.store_values()
        self.n = idx + 1
        self.load()

    def _add(self) -> None:
        self.store_values()
        self.extra_count = self.count() + 1
        self.n = self.extra_count
        self.load()

    def _remove(self) -> None:
        if self.n == 1:
            QMessageBox.information(self, "Запись", "Первую запись удалить нельзя — очистите поля.")
            return
        if QMessageBox.question(self, "Удалить запись", f"Удалить запись {self.n}?") != QMessageBox.Yes:
            return
        total = self.count()
        for i in range(self.n, total + 1):  # shift following entries down
            for s, *_ in self.fields:
                nxt = self.ed.own.pop(key(self.prefix, i + 1, s), "") if i < total else ""
                self.ed.own.pop(key(self.prefix, i, s), None)
                if nxt:
                    self.ed.own[key(self.prefix, i, s)] = nxt
        self.extra_count = max(1, total - 1)
        self.n -= 1
        self.load()
        self.ed.changed.emit()

    # ---- values
    def value(self, suffix: str) -> str:
        """Effective value in the current entry: own, else inherited (entry 1 only)."""
        k = key(self.prefix, self.n, suffix)
        w = self.w.get(suffix)
        own = text_of(w) if w else self.ed.own.get(k, "")
        return own or (self.ed.inh.get(k, "") if self.n == 1 else "")

    def store_values(self) -> None:
        for s, w in self.w.items():
            k = key(self.prefix, self.n, s)
            v = text_of(w).strip()
            if v:
                self.ed.own[k] = v
            else:
                self.ed.own.pop(k, None)

    def load(self) -> None:
        self.loading = True
        if self.listable:
            self._refresh_entries()
            self.loading = True
        for s, w in self.w.items():
            k = key(self.prefix, self.n, s)
            hint = self.ed.inh.get(k, "") if self.n == 1 else ""
            if isinstance(w, ListCombo):
                w.setEditText(self.ed.own.get(k, ""))
                w.lineEdit().setPlaceholderText(f"из шаблона: {hint}" if hint else HINT.get(s, ""))
            elif isinstance(w, QLineEdit):
                w.setText(self.ed.own.get(k, ""))
                w.setPlaceholderText(f"из шаблона: {hint}" if hint and s != "telefon" else
                                     ("из шаблона" if hint else HINT.get(s, "")))
            else:
                self._fill_combo(s, w, self.ed.own.get(k, ""), hint)
        self.loading = False
        self._refresh_completers()

    def _choices(self, suffix: str) -> list[tuple[str, str]]:
        con = self.ed.con
        if suffix == "millat":
            return [(label, v) for v, label, _ in store.nationalities(con)]
        if suffix == "tuman":
            return [(t, t) for _, _, t in store.tumans(con)]
        if suffix == "mahalla":
            return [(store.mahalla_title(m), m["erp_label"]) for m in store.mahallas(con, self.value("tuman") or None)]
        if suffix in ("tashkilot_turi", "darajasi"):
            rule = edu_rules().get(self.value("talim_turi"))
            vals = rule[suffix] if rule else []
            return [(v, v) for v in vals]
        base = "q" if self.prefix == "q" else ("uy" if self.prefix == "uy" else "ota")
        return [(v, v) for v in options().get(f"{base}_{suffix}", [])]

    def _fill_combo(self, suffix: str, w: QComboBox, current: str, hint: str) -> None:
        items = self._choices(suffix)
        labels = dict((d, t) for t, d in items)
        w.blockSignals(True)
        w.clear()
        empty = f"— как в шаблоне: {labels.get(hint, hint)} —" if hint else "— не задано —"
        w.addItem(empty, "")
        for text, data in items:
            w.addItem(text, data)
        if current and current not in labels:
            w.addItem(f"⚠ нет в справочнике: {current}", current)  # never silently drop a stored value
        w.setCurrentIndex(max(0, w.findData(current)) if current else 0)
        w.blockSignals(False)

    def _changed(self, suffix: str) -> None:
        if self.loading:
            return
        if suffix == "tashkilot_turi":
            self._refresh_completers()
        deps = {"talim_turi": ("tashkilot_turi", "darajasi"), "tuman": ("mahalla",)}.get(suffix, ())
        if deps:
            self.store_values()
            self.loading = True
            for d in deps:
                k = key(self.prefix, self.n, d)
                self._fill_combo(d, self.w[d], self.ed.own.get(k, ""), self.ed.inh.get(k, "") if self.n == 1 else "")
            self.loading = False
        self._edited()

    def _edited(self, *_) -> None:
        if not self.loading:
            self.ed.changed.emit()

    # ---- institution / specialty from ERP (read-only lookups, cached locally)
    def _refresh_completers(self) -> None:
        for suffix, names in (("tashkilot_nomi", lambda: store.institutions(self.ed.con, self.value("tashkilot_turi"))),
                              ("mutaxassisligi", lambda: store.specialties(self.ed.con, self.value("tashkilot_nomi")))):
            w = self.w.get(suffix)
            if not isinstance(w, ListCombo):
                continue
            items = names()
            if items == [w.itemText(i) for i in range(w.count())]:
                continue  # unchanged: don't disturb the text being typed
            text = w.currentText()
            w.blockSignals(True)
            w.clear()
            w.addItems(items)
            w.setEditText(text)
            w.blockSignals(False)

    def _open_list(self, suffix: str) -> None:
        """▼ pressed on an empty list: load it from ERP (registry / specialties), then open it."""
        if not self.ed.lookup:
            return
        if suffix == "mutaxassisligi":
            self._load_specialties(lambda _inst, _names: self._popup(suffix))
        elif not self.value("tashkilot_turi"):
            QMessageBox.information(self, "ERP", "Сначала выберите «Ta'lim turi» и «Tashkilot turi».")
        else:
            self._with_registry(lambda: (self._refresh_completers(), self._popup(suffix)))

    def _popup(self, suffix: str) -> None:
        w = self.w[suffix]
        if w.count():
            w.showPopup()
        else:
            QMessageBox.information(self, "ERP", f"В реестре ERP нет учреждений типа «{self.value('tashkilot_turi')}».")

    def _busy(self, suffix: str, on: bool) -> None:
        b = self.btn[suffix]
        b.setEnabled(not on)
        b.setText("Загружаю из ERP…" if on else LOOKUP_BTN[suffix])

    def _with_registry(self, then) -> None:
        """Institution registry lives in the local DB; downloaded from ERP once (read-only API, ~5k names)."""
        if store.institutions_count(self.ed.con):
            then()
            return
        from . import erp
        self._busy("tashkilot_nomi", True)

        def done(rows):
            self._busy("tashkilot_nomi", False)
            if rows is None:
                return
            store.replace_institutions(self.ed.con, rows)
            self._refresh_completers()
            then()
        self.ed.lookup("Загрузка справочника учреждений", erp.download_institutions, done)

    def _find_institution(self) -> None:
        turi = self.value("tashkilot_turi")
        if not turi:
            QMessageBox.information(self, "ERP", "Сначала выберите «Ta'lim turi» и «Tashkilot turi».")
            return
        self._with_registry(lambda: self._choose_institution(turi))

    def _choose_institution(self, turi: str) -> None:
        names = store.institutions(self.ed.con, turi)
        if not names:
            QMessageBox.information(self, "ERP", f"В реестре ERP нет учреждений типа «{turi}». Выберите другой «Tashkilot turi».")
            return
        picked = pick(self, f"Учреждения ERP: {turi}", names, self.w["tashkilot_nomi"].text().strip())
        if picked:
            self.w["tashkilot_nomi"].setEditText(picked)
            self._refresh_completers()
            self._edited()

    def _pick_specialty(self) -> None:
        self._load_specialties(self._choose_specialty)

    def _load_specialties(self, then) -> None:
        inst, turi = self.value("tashkilot_nomi"), self.value("tashkilot_turi")
        if not inst:
            QMessageBox.information(self, "ERP", "Сначала выберите «Tashkilot nomi».")
            return
        cached = store.specialties(self.ed.con, inst)
        if cached:
            then(inst, cached)
            return
        iid = store.institution_id(self.ed.con, turi, inst)
        if iid is None:
            QMessageBox.information(self, "ERP", f"«{inst}» нет в реестре ERP для «{turi}». "
                                    "Выберите учреждение кнопкой «Найти в ERP…».")
            return
        from . import erp
        self._busy("mutaxassisligi", True)

        def done(names):
            self._busy("mutaxassisligi", False)
            if names is None:
                return
            store.save_specialties(self.ed.con, inst, names)
            self._refresh_completers()
            if not names:
                QMessageBox.information(self, "ERP", "У этого учреждения в ERP нет списка специальностей.")
                return
            then(inst, names)
        self.ed.lookup(f"Специальности: {inst}", lambda page: erp.fetch_specialties(page, iid), done)

    def _choose_specialty(self, inst: str, names: list[str]) -> None:
        picked = pick(self, f"Специальности: {inst}", names, "")
        if picked:
            self.w["mutaxassisligi"].setEditText(picked)
            self._edited()


class FormEditor(QTabWidget):
    """Tabs Отец / Мать / Адрес проживания / Дополнительные сведения. own = this object's values, inh = hints."""
    changed = Signal()

    def __init__(self, con, list_entries: bool, lookup=None):
        super().__init__()
        self.con, self.list_entries = con, list_entries
        self.lookup = lookup  # lookup(title, fn(page), callback(result|None))
        self.own: dict[str, str] = {}
        self.inh: dict[str, str] = {}
        self.groups: list[Group] = []
        for title, blocks in (("Отец", [("Основное", "ota", PARENT_BASE, False), ("Образование", "ota", PARENT_EDU, True)]),
                              ("Мать", [("Основное", "ona", PARENT_BASE, False), ("Образование", "ona", PARENT_EDU, True)]),
                              ("Адрес проживания", [("Yashash manzili", "uy", ADDRESS, True)]),
                              ("Дополнительные сведения", [("Qoʻshimcha maʻlumotlar (в ERP нужны все 19 полей)", "q", EXTRA_FIELDS, False)])):
            page = QWidget()
            lay = QVBoxLayout(page)
            for b in blocks:
                g = Group(self, *b)
                self.groups.append(g)
                lay.addWidget(g)
            lay.addStretch(1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            self.addTab(scroll, title)

    def set_data(self, own: dict[str, str], inherited: dict[str, str]) -> None:
        self.own, self.inh = dict(own), dict(inherited)
        for g in self.groups:
            g.n, g.extra_count = 1, 1
            g.load()

    def set_inherited(self, inherited: dict[str, str]) -> None:
        self.values()
        self.inh = dict(inherited)
        for g in self.groups:
            g.load()

    def values(self) -> dict[str, str]:
        for g in self.groups:
            g.store_values()
        return {k: v for k, v in self.own.items() if v}


def pick(parent, title: str, items: list[str], query: str) -> str | None:
    """Choose one of items; filter box; double-click or OK."""
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.resize(620, 560)
    lay = QVBoxLayout(dlg)
    from .erp import matches_query
    flt = QLineEdit(placeholderText="Фильтр: слова из названия в любом порядке")
    lst = QListWidget()
    lst.addItems(items)

    def apply(t: str) -> None:
        first = None
        for i in range(lst.count()):
            hit = matches_query(lst.item(i).text(), t)
            lst.item(i).setHidden(not hit)
            if hit and first is None:
                first = i
        if first is not None:
            lst.setCurrentRow(first)
    flt.textChanged.connect(apply)
    lst.itemDoubleClicked.connect(lambda _it: dlg.accept())
    head = QLabel(f"Всего: {len(items)}. Сузьте фильтром, двойной щелчок — выбрать.")
    lay.addWidget(head)
    lay.addWidget(flt)
    lay.addWidget(lst, 1)
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    lay.addWidget(bb)
    lst.setCurrentRow(0)
    flt.setText(query)
    if dlg.exec() != QDialog.Accepted or not lst.currentItem() or lst.currentItem().isHidden():
        return None
    return lst.currentItem().text()


def _errors_label() -> QLabel:
    lbl = QLabel()
    lbl.setWordWrap(True)
    lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lbl


def show_errors(lbl: QLabel, errs: list[str]) -> None:
    lbl.setObjectName("errors" if errs else "ok")
    lbl.setText("Проверка: " + ("\n• " + "\n• ".join(errs) if errs else "ошибок нет ✓"))
    lbl.style().unpolish(lbl)
    lbl.style().polish(lbl)


# ---------------- student dialog ----------------

class StudentDialog(QDialog):
    def __init__(self, parent, con, erp_id: str, lookup=None):
        super().__init__(parent)
        self.con, self.erp_id = con, erp_id
        self.setWindowTitle(f"Анкета ученика · ID {erp_id}")
        self.resize(900, 760)
        _, fio, tid = next(s for s in store.students(con) if s[0] == erp_id)
        lay = QVBoxLayout(self)
        top = QFormLayout()
        self.fio = QLineEdit(fio or "")
        self.tpl = QComboBox()
        for t_id, name, dflt in store.templates(con):
            self.tpl.addItem(f"★ {name}" if dflt else name, None if dflt else t_id)
        self.tpl.setCurrentIndex(max(0, self.tpl.findData(tid)))
        self.tpl.currentIndexChanged.connect(lambda: (self.form.set_inherited(store.inherited(con, self.tpl.currentData())), self._check()))
        top.addRow("ФИО (хранится только у вас)", self.fio)
        top.addRow("Шаблон", self.tpl)
        lay.addLayout(top)
        hint = QLabel("Пустое поле = значение из шаблона (показано серым). Заполненное поле — только для этого ученика.")
        hint.setObjectName("muted")
        lay.addWidget(hint)
        self.form = FormEditor(con, list_entries=True, lookup=lookup)
        self.form.set_data(store.student_values(con, erp_id), store.inherited(con, tid))
        self.form.changed.connect(self._check)
        lay.addWidget(self.form, 1)
        self.err = _errors_label()
        lay.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Сохранить анкету")
        bb.button(QDialogButtonBox.Cancel).setText("Отмена")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._saved_state = self._state()
        self._check()

    def _state(self):
        return self.fio.text(), self.tpl.currentData(), tuple(sorted(self.form.values().items()))

    def merged(self) -> dict:
        rec = store.inherited(self.con, self.tpl.currentData()) | self.form.values()
        return rec | {"erp_id": self.erp_id}

    def _check(self) -> None:
        show_errors(self.err, rules.validate(self.merged()))

    def _save(self) -> None:
        store.update_student(self.con, self.erp_id, self.fio.text(), self.tpl.currentData(), self.form.values())
        self._saved_state = self._state()
        self.accept()

    def reject(self) -> None:
        if self._state() != self._saved_state and QMessageBox.question(
                self, "Несохранённые изменения", "Закрыть анкету без сохранения изменений?") != QMessageBox.Yes:
            return
        super().reject()


# ---------------- templates tab ----------------

class TemplatesTab(QWidget):
    templates_changed = Signal()

    def __init__(self, con, lookup=None):
        super().__init__()
        self.con, self.tid = con, None
        self.dirty = False
        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._select)
        ll.addWidget(self.list, 1)
        for text, fn in (("Новый шаблон", self._new), ("Сделать основным", self._make_default), ("Удалить", self._delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            ll.addWidget(b)
        right = QWidget()
        rl = QVBoxLayout(right)
        row = QHBoxLayout()
        self.name = QLineEdit()
        row.addWidget(QLabel("Название:"))
        row.addWidget(self.name, 1)
        save = QPushButton("Сохранить шаблон")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        row.addWidget(save)
        rl.addLayout(row)
        self.state = QLabel()
        rl.addWidget(self.state)
        self.info = QLabel()
        self.info.setObjectName("muted")
        self.info.setWordWrap(True)
        rl.addWidget(self.info)
        self.form = FormEditor(con, list_entries=False, lookup=lookup)
        self.form.changed.connect(lambda: self._mark(True))
        self.name.textEdited.connect(lambda _t: self._mark(True))
        rl.addWidget(self.form, 1)
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([260, 900])
        QVBoxLayout(self).addWidget(split)
        self.reload()

    def reload(self, select: int | None = None) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for tid, name, dflt in store.templates(self.con):
            it = QListWidgetItem(f"★ {name}" if dflt else name)
            it.setData(Qt.UserRole, tid)
            self.list.addItem(it)
        self.list.blockSignals(False)
        ids = [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]
        self.list.setCurrentRow(ids.index(select) if select in ids else 0)

    def _mark(self, dirty: bool, text: str = "") -> None:
        self.dirty = dirty
        self.state.setObjectName("warn" if dirty else "ok")
        self.state.setText("● Есть несохранённые изменения — нажмите «Сохранить шаблон»" if dirty else text)
        self.state.style().unpolish(self.state)
        self.state.style().polish(self.state)

    def confirm_leave(self) -> bool:
        """Unsaved template edits: save / discard / stay. True = may leave."""
        if not self.dirty:
            return True
        ans = QMessageBox.question(self, "Шаблон не сохранён", f"Сохранить изменения шаблона «{self.name.text()}»?",
                                   QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if ans == QMessageBox.Cancel:
            return False
        return self._save() if ans == QMessageBox.Save else True

    def _select(self, it, prev=None) -> None:
        if not it:
            return
        if prev is not None and not self.confirm_leave():
            self.list.blockSignals(True)
            self.list.setCurrentItem(prev)
            self.list.blockSignals(False)
            return
        self.tid = it.data(Qt.UserRole)
        dflt = self.tid == store.default_template(self.con)
        self.name.setText(it.text().removeprefix("★ "))
        self.info.setText("Основной шаблон: его значения получают все ученики, если поле не задано ни в их шаблоне, ни в анкете."
                          if dflt else "Дополнительный шаблон: пустые поля берутся из основного шаблона (показаны серым).")
        self.form.set_data(store.template_values(self.con, self.tid),
                           {} if dflt else store.template_values(self.con, store.default_template(self.con)))
        self._mark(False)

    def _save(self) -> bool:
        try:
            self.tid = store.save_template(self.con, self.tid, self.name.text(), self.form.values())
        except Exception as e:  # duplicate name, empty name
            QMessageBox.warning(self, "Шаблон", f"Не сохранено: {e}")
            return False
        name = self.name.text().strip()
        self.dirty = False
        self.reload(self.tid)
        self._mark(False, f"✓ Шаблон «{name}» сохранён в {datetime.now():%H:%M:%S}. Ученики с этим шаблоном уже получают новые значения.")
        self.templates_changed.emit()
        return True

    def _new(self) -> None:
        n = 1
        names = {t[1] for t in store.templates(self.con)}
        while f"Шаблон {n}" in names:
            n += 1
        tid = store.save_template(self.con, None, f"Шаблон {n}", {})
        self.reload(tid)
        self.templates_changed.emit()

    def _make_default(self) -> None:
        if self.tid:
            store.set_default_template(self.con, self.tid)
            self.reload(self.tid)
            self.templates_changed.emit()

    def _delete(self) -> None:
        if not self.tid or QMessageBox.question(self, "Удалить шаблон", f"Удалить шаблон «{self.name.text()}»?") != QMessageBox.Yes:
            return
        try:
            store.delete_template(self.con, self.tid)
        except ValueError as e:
            QMessageBox.warning(self, "Шаблон", str(e))
            return
        self.reload()
        self.templates_changed.emit()


# ---------------- dictionaries tab ----------------

class DictionariesTab(QWidget):
    def __init__(self, con, lookup=None):
        super().__init__()
        self.con, self.lookup = con, lookup
        lay = QHBoxLayout(self)

        nat = QGroupBox("Национальности")
        nl = QVBoxLayout(nat)
        self.nat = QTableWidget(0, 3)
        self.nat.setHorizontalHeaderLabels(["Название", "Значение в ERP", "Показывать"])
        self.nat.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.nat.itemChanged.connect(lambda it: self._toggle(it, "nationality"))
        nl.addWidget(self.nat)
        add = QPushButton("Добавить национальность…")
        add.clicked.connect(self._add_nat)
        nl.addWidget(add)

        inst = QGroupBox("Учреждения ERP (Tashkilot nomi)")
        il = QVBoxLayout(inst)
        self.inst_info = QLabel()
        self.inst_info.setWordWrap(True)
        il.addWidget(self.inst_info)
        self.inst_btn = QPushButton("Обновить из ERP")
        self.inst_btn.clicked.connect(self._update_institutions)
        il.addWidget(self.inst_btn)
        nl.addWidget(inst)

        addr = QGroupBox("Адреса: область → район (Tuman) → махалля")
        al = QVBoxLayout(addr)
        note = QLabel("Страна по умолчанию — O‘ZBEKISTON, область — Toshkent viloyati. В ERP поле «Tuman» для Чирчика — "
                      "«Chirchiq shahri»: отдельных районов внутри города в ERP нет. Махалли — точные записи ERP. "
                      "Латинские и кириллические двойники — разные записи ERP, оба варианта сохранены.")
        note.setWordWrap(True)
        note.setObjectName("muted")
        al.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(QLabel("Район:"))
        self.tuman = QComboBox()
        self.tuman.addItems([f"{name}  ({vil})" for _, vil, name in store.tumans(con)])
        self.tuman.currentIndexChanged.connect(self._load_mahallas)
        row.addWidget(self.tuman, 1)
        al.addLayout(row)
        self.mah = QTableWidget(0, 5)
        self.mah.setHorizontalHeaderLabels(["Махалля", "Алфавит", "Код ERP", "Вариант на другом алфавите", "Показывать"])
        self.mah.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.mah.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.mah.itemChanged.connect(lambda it: self._toggle(it, "mahalla"))
        al.addWidget(self.mah)

        lay.addWidget(nat, 2)
        lay.addWidget(addr, 3)
        self.reload()

    def _update_institutions(self) -> None:
        from . import erp
        self.inst_btn.setEnabled(False)
        self.inst_btn.setText("Загружаю из ERP…")

        def done(rows):
            self.inst_btn.setEnabled(True)
            self.inst_btn.setText("Обновить из ERP")
            if rows is None:
                return
            if not rows:  # never wipe a working registry with an empty answer
                QMessageBox.warning(self, "ERP", "ERP вернул пустой список — справочник не изменён.")
                return
            store.replace_institutions(self.con, rows)
            self._show_institutions()
            QMessageBox.information(self, "ERP", f"Справочник обновлён: {store.institutions_count(self.con)} учреждений.")
        self.lookup("Обновление справочника учреждений", erp.download_institutions, done)

    def _show_institutions(self) -> None:
        n = store.institutions_count(self.con)
        self.inst_info.setText(f"В базе: {n} учреждений." if n else
                               "Справочник пуст — загрузится сам при первом «Найти в ERP…» или нажмите кнопку.")
        self.inst_btn.setVisible(self.lookup is not None)

    def reload(self) -> None:
        self._show_institutions()
        self._fill(self.nat, [(label, v, a, v) for v, label, a in store.nationalities(self.con, active_only=False)])
        self._load_mahallas()

    def _load_mahallas(self) -> None:
        tumans = store.tumans(self.con)
        name = tumans[self.tuman.currentIndex()][2] if tumans and self.tuman.currentIndex() >= 0 else None
        by_label = {m["erp_label"]: m for m in store.mahallas(self.con, name, active_only=False)}
        rows = [(m["name"], m["script"], m["code"], by_label[m["pair"]]["name"] if m["pair"] in by_label else "",
                 m["active"], m["erp_label"]) for m in by_label.values()]
        self._fill(self.mah, [(*r[:4], r[4], r[5]) for r in rows])

    def _fill(self, table: QTableWidget, rows: list[tuple]) -> None:
        table.blockSignals(True)
        table.setRowCount(len(rows))
        for r, (*cells, active, ident) in enumerate(rows):
            for c, text in enumerate(cells):
                it = QTableWidgetItem(str(text))
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                table.setItem(r, c, it)
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if active else Qt.Unchecked)
            chk.setData(Qt.UserRole, ident)
            table.setItem(r, len(cells), chk)
        table.blockSignals(False)

    def _toggle(self, it: QTableWidgetItem, table: str) -> None:
        if it.data(Qt.UserRole):
            store.set_active(self.con, table, it.data(Qt.UserRole), it.checkState() == Qt.Checked)

    def _add_nat(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Новая национальность")
        form = QFormLayout(dlg)
        erp_val = QComboBox()
        erp_val.setEditable(True)
        erp_val.addItems(options()["ota_millat"])
        erp_val.setInsertPolicy(QComboBox.NoInsert)
        erp_val.completer().setFilterMode(Qt.MatchContains)
        erp_val.completer().setCompletionMode(QCompleter.PopupCompletion)
        label = QLineEdit()
        form.addRow("Значение в ERP (только из списка ERP)", erp_val)
        form.addRow("Название в приложении", label)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            store.add_nationality(self.con, erp_val.currentText(), label.text())
        except ValueError as e:
            QMessageBox.warning(self, "Национальность", str(e))
        self.reload()
