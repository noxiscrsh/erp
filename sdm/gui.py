"""Student Data Manager window. Data: sdm.store (SQLite). Filling: sdm.runner. Playwright lives ONLY in BrowserWorker's thread."""
import os
import queue
import sys
import threading
from datetime import datetime

from PySide6.QtCore import QItemSelectionModel, QObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from . import erp, rules, runner, store
from .gui_forms import DictionariesTab, StudentDialog, TemplatesTab

STEP_COLS = ("ota", "ona", "uy", "qoshimcha")
HEADERS = ["ID", "ФИО", "Шаблон", "Отец", "Мать", "Адрес", "Доп. сведения", "Статус"]
STATUS_RU = {"saved": "сохранено", "unchanged": "без изменений", "dry-ok": "проверено", "skipped": "пропущено",
             "error": "ошибка", None: "ожидает"}
STATUS_COLOR = {"saved": "#2e9d5b", "unchanged": "#2e9d5b", "dry-ok": "#3a7bd5", "skipped": "#c08a1e", "error": "#d64545"}
OVERALL_COLOR = {"ошибка": "#d64545", "ошибка в анкете": "#d64545", "сохранено": "#2e9d5b", "проверено": "#3a7bd5"}
OVERALL = ("все", "ожидает", "проверено", "сохранено", "ошибка", "ошибка в анкете", "анкета пустая")



def repolish(w: QWidget) -> None:
    """Re-apply the stylesheet after objectName changed."""
    w.style().unpolish(w)
    w.style().polish(w)


# ---------------- worker (own thread, owns Playwright) ----------------

class BrowserWorker(QObject):
    event = Signal(str)
    chrome = Signal(str)
    current = Signal(str, str)
    marked = Signal(str, str, str, str)
    progress = Signal(int, int)
    ask = Signal(str, str, list)
    finished = Signal(bool)
    result = Signal(str, object)  # (tag, value or Exception) for read-only ERP lookups

    def __init__(self):
        super().__init__()
        self.jobs: queue.Queue = queue.Queue()
        self.stop_flag = threading.Event()
        self._answers: queue.Queue = queue.Queue()
        self._dry = True
        self._con = None
        self._pw = self._ctx = self._page = None

    # GUI thread
    def submit(self, recs: list[dict], dry: bool) -> None:
        self.stop_flag.clear()
        self.jobs.put(("fill", recs, dry))

    def call(self, tag: str, fn) -> None:
        self.jobs.put(("call", tag, fn))

    def connect_browser(self) -> None:
        self.jobs.put(("connect",))

    def answer(self, choice: str) -> None:
        self._answers.put(choice)

    def shutdown(self) -> None:
        self.stop_flag.set()
        self._answers.put("stop")  # unblock a pending confirmation: form is closed WITHOUT saving
        self.jobs.put(None)

    # worker thread
    @Slot()
    def loop(self) -> None:
        self._con = runner.db()  # own connection, created in this thread
        while (job := self.jobs.get()) is not None:
            try:
                self._ensure_page()
                if job[0] == "fill":
                    self._fill(*job[1:])
                elif job[0] == "call":
                    self.result.emit(job[1], job[2](self._page))
            except Exception as e:  # browser closed by user, login aborted, ...
                self.event.emit(f"Ошибка браузера: {type(e).__name__}: {str(e).splitlines()[0][:150] if str(e) else ''}")
                self._drop_browser()
                if job[0] == "fill":
                    self.finished.emit(False)
                elif job[0] == "call":
                    self.result.emit(job[1], e)
        self._drop_browser()

    def _ensure_page(self) -> None:
        if self._page is not None and not self._page.is_closed():
            return
        self._drop_browser()
        from playwright.sync_api import sync_playwright
        self.chrome.emit("запуск…")
        self._pw = sync_playwright().start()
        self._ctx, self._page = erp.open_browser(self._pw)
        self._page.on("close", lambda _p: self.chrome.emit("окно закрыто"))
        self.chrome.emit("ожидание входа")
        self.event.emit("Браузер открыт. Если нужно — войдите в ERP в этом окне (логин и пароль вводите сами).")
        erp.ensure_login(self._page)
        self.chrome.emit("подключено")
        self.event.emit("Вход в ERP выполнен")

    def _drop_browser(self) -> None:
        for close in (lambda: self._ctx and self._ctx.close(), lambda: self._pw and self._pw.stop()):
            try:
                close()
            except Exception:  # already gone
                pass
        self._pw = self._ctx = self._page = None
        self.chrome.emit("не подключено")

    def _confirm(self, erp_id: str, title: str, changed: list[str]) -> str:
        if self._dry:  # runner never asks in dry-run; double lock anyway
            self.event.emit("ВНИМАНИЕ: запрос сохранения в пробном режиме отклонён")
            return "skip"
        while not self._answers.empty():  # a stale answer must never approve a new form
            self._answers.get_nowait()
        self.ask.emit(erp_id, title, changed)
        return self._answers.get()

    def _fill(self, recs: list[dict], dry: bool) -> None:
        self._dry = dry
        hooks = runner.Hooks(confirm=self._confirm, event=self.event.emit, step=self.current.emit,
                             marked=self.marked.emit, should_stop=self.stop_flag.is_set)
        ok = runner.fill_queue(self._page, self._con, recs, dry, False, hooks, self.progress.emit)
        self.current.emit("", "")
        self.finished.emit(ok)


# ---------------- dialogs ----------------

class ConfirmDialog(QDialog):
    def __init__(self, parent, erp_id: str, title: str, changed: list[str]):
        super().__init__(parent)
        self.choice = "skip"  # closing the dialog = skip, never save
        self.setWindowTitle("Подтверждение сохранения")
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>Ученик ID {erp_id}</b><br>Форма «{title}» заполнена и проверена.<br>"
                      f"Изменено полей: {len(changed)}. Проверьте форму в окне браузера.")
        head.setWordWrap(True)
        lay.addWidget(head)
        lst = QListWidget()
        lst.addItems(changed)
        lay.addWidget(lst)
        row = QHBoxLayout()
        for text, choice, obj in (("Сохранить", "save", "primary"), ("Пропустить", "skip", ""), ("Остановить выполнение", "stop", "danger")):
            b = QPushButton(text)
            b.setObjectName(obj)
            b.setAutoDefault(choice == "skip")
            b.setDefault(choice == "skip")  # Enter must not save by accident
            b.clicked.connect(lambda _=False, c=choice: self._pick(c))
            row.addWidget(b)
        lay.addLayout(row)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()


class AddStudentDialog(QDialog):
    def __init__(self, parent, con):
        super().__init__(parent)
        self.setWindowTitle("Новый ученик")
        form = QFormLayout(self)
        self.erp_id, self.fio, self.tpl = QLineEdit(), QLineEdit(), QComboBox()
        self.erp_id.setPlaceholderText("цифры из ERP")
        for tid, name, dflt in store.templates(con):
            self.tpl.addItem(f"★ {name}" if dflt else name, None if dflt else tid)
        form.addRow("ERP ID", self.erp_id)
        form.addRow("ФИО", self.fio)
        form.addRow("Шаблон", self.tpl)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)


class PickStudentsDialog(QDialog):
    """Results of a read-only ERP lookup; the user ticks whom to add to the local DB."""

    def __init__(self, parent, title: str, found: list[tuple[str, str]], known: set[str]):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Найдено: {len(found)}. Уже в приложении: {sum(i in known for i, _ in found)}."))
        self.list = QListWidget()
        for i, fio in found:
            it = QListWidgetItem(f"{i}  {fio}" + ("   (уже есть)" if i in known else ""))
            it.setData(Qt.UserRole, (i, fio))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked if i in known else Qt.Checked)
            self.list.addItem(it)
        lay.addWidget(self.list)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Добавить отмеченных")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def picked(self) -> list[tuple[str, str]]:
        return [self.list.item(r).data(Qt.UserRole) for r in range(self.list.count())
                if self.list.item(r).checkState() == Qt.Checked]


# ---------------- main window ----------------

def _stat_card(title: str) -> tuple[QFrame, QLabel]:
    f = QFrame()
    f.setObjectName("card")
    v = QVBoxLayout(f)
    val, cap = QLabel("0"), QLabel(title)
    val.setObjectName("cardValue")
    cap.setObjectName("cardTitle")
    v.addWidget(val)
    v.addWidget(cap)
    return f, val


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Student Data Manager — ERP.MAKTAB.UZ")
        self.resize(1360, 860)
        self.con = store.connect()
        self.recs: dict[str, dict] = {}
        self.errors: dict[str, list[str]] = {}
        self.status: dict = {}
        self.running = False
        self.dark = False
        self._callbacks: dict[str, object] = {}
        self._lookup_n = 0

        self.worker = BrowserWorker()
        self.thread = QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.loop)
        self.worker.event.connect(self.log)
        self.worker.chrome.connect(lambda s: self.cards["chrome"].setText(s))
        self.worker.current.connect(self._on_current)
        self.worker.marked.connect(lambda *_: self.refresh())
        self.worker.progress.connect(self._on_progress)
        self.worker.ask.connect(self._on_ask)
        self.worker.finished.connect(self._on_finished)
        self.worker.result.connect(self._on_result)
        self.thread.start()

        self._build()
        self.apply_theme()
        if dst := store.backup(self.con):
            self.log(f"Резервная копия базы: {dst.name}")
        self.refresh()

    # ---- layout
    def _build(self) -> None:
        tabs = QTabWidget()
        tabs.addTab(self._students_tab(), "Ученики")
        self.templates = TemplatesTab(self.con, lookup=self.erp_lookup)
        self.templates.templates_changed.connect(self.refresh)
        tabs.addTab(self.templates, "Шаблоны")
        self.dicts = DictionariesTab(self.con, lookup=self.erp_lookup)
        tabs.addTab(self.dicts, "Справочники")
        tabs.currentChanged.connect(lambda i: self.refresh() if i == 0 else None)
        root = QWidget()
        rl = QVBoxLayout(root)
        cl = QHBoxLayout()
        title = QLabel("<b>Student Data Manager</b> · Чирчик · данные хранятся только на этом компьютере")
        cl.addWidget(title, 1)
        bk = QPushButton("Резервная копия")
        bk.clicked.connect(self._backup)
        self.theme_btn = QPushButton("Тёмная тема")
        self.theme_btn.clicked.connect(self.toggle_theme)
        cl.addWidget(bk)
        cl.addWidget(self.theme_btn)
        rl.addLayout(cl)
        rl.addWidget(tabs, 1)
        self.setCentralWidget(root)
        self.tabs = tabs

    def _students_tab(self) -> QWidget:
        root = QWidget()
        lay = QVBoxLayout(root)
        cards = QGridLayout()
        self.cards = {}
        for i, (k, title) in enumerate((("total", "Всего учеников"), ("pending", "Ожидают"), ("ok", "Проверено / сохранено"),
                                        ("err", "С ошибками"), ("chrome", "Браузер"))):
            f, v = _stat_card(title)
            self.cards[k] = v
            cards.addWidget(f, 0, i)
        self.cards["chrome"].setText("не подключено")
        lay.addLayout(cards)

        self.mode_banner = QLabel(alignment=Qt.AlignCenter)
        lay.addWidget(self.mode_banner)

        bar = QHBoxLayout()
        for text, fn in (("Добавить ученика", self._add_student), ("Найти в ERP…", self._find_in_erp),
                         ("Незаполненные из ERP", self._unfilled_from_erp), ("Открыть анкету", self._open_selected),
                         ("Удалить", self._delete_selected)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addStretch(1)
        self.search = QLineEdit(placeholderText="Поиск по ID или ФИО")
        self.search.textChanged.connect(self.apply_filter)
        self.status_filter = QComboBox()
        self.status_filter.addItems(OVERALL)
        self.status_filter.currentIndexChanged.connect(self.apply_filter)
        bar.addWidget(self.search, 2)
        bar.addWidget(QLabel("Статус:"))
        bar.addWidget(self.status_filter)
        lay.addLayout(bar)

        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.cellDoubleClicked.connect(lambda r, _c: self._open(self.table.item(r, 0).text()))
        self.table.itemSelectionChanged.connect(self._show_row_errors)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(QLabel("<b>Проверка анкеты</b>"))
        self.err_view = QPlainTextEdit(readOnly=True)
        rl.addWidget(self.err_view, 1)
        rl.addWidget(QLabel("<b>Журнал</b>"))
        self.log_view = QPlainTextEdit(readOnly=True)
        self.log_view.setMaximumBlockCount(5000)
        rl.addWidget(self.log_view, 2)
        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(right)
        split.setSizes([900, 440])
        lay.addWidget(split, 1)

        run = QHBoxLayout()
        self.dry_box = QCheckBox("Пробный режим (ничего не сохранять)")
        self.dry_box.setChecked(True)
        self.dry_box.toggled.connect(self._update_mode)
        self.connect_btn = QPushButton("Подключить браузер")
        self.connect_btn.clicked.connect(self.worker.connect_browser)
        self.run_sel = QPushButton("Заполнить выбранных")
        self.run_sel.setObjectName("primary")
        self.run_sel.clicked.connect(lambda: self.start(self.selected_ids()))
        self.run_all = QPushButton("Заполнить все ожидающие")
        self.run_all.setToolTip("Все со статусом «ожидает» и «проверено» (после пробного прогона), по очереди")
        self.run_all.clicked.connect(lambda: self.start([i for i in self.recs if self.overall(i) in ("ожидает", "проверено")]))
        self.run_err = QPushButton("Повторить с ошибками")
        self.run_err.clicked.connect(lambda: self.start([i for i in self.recs if self.overall(i) == "ошибка"]))
        self.stop_btn = QPushButton("Остановить")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.request_stop)
        for w in (self.dry_box, self.connect_btn, self.run_sel, self.run_all, self.run_err, self.stop_btn):
            run.addWidget(w)
        lay.addLayout(run)
        prog = QHBoxLayout()
        self.now_lbl = QLabel("Ожидание")
        self.bar = QProgressBar()
        prog.addWidget(self.now_lbl, 1)
        prog.addWidget(self.bar, 2)
        lay.addLayout(prog)
        self._update_mode()
        return root

    # ---- data
    def refresh(self) -> None:
        self.recs = {r["erp_id"]: r for r in store.records(self.con)}
        self.errors = {i: e for i, r in self.recs.items() if (e := rules.validate(r))}
        self.status = runner.statuses(self.con)
        selected = set(self.selected_ids())
        self.table.setRowCount(len(self.recs))
        counts = {"pending": 0, "ok": 0, "err": 0}
        for row, (i, rec) in enumerate(self.recs.items()):
            st = self.status.get(i, {})
            planned = runner.plans(rec)
            cells = [i, rec["fio"], rec["shablon"]]
            for c, text in enumerate(cells):
                self.table.setItem(row, c, QTableWidgetItem(text))
            for col, step in enumerate(STEP_COLS, start=3):
                code, msg = st.get(step, (None, "")) if step in planned else ("-", "нет данных в анкете")
                it = QTableWidgetItem("—" if code == "-" else STATUS_RU.get(code, code))
                it.setToolTip(msg)
                if code in STATUS_COLOR:
                    it.setForeground(QColor(STATUS_COLOR[code]))
                self.table.setItem(row, col, it)
            ov = self.overall(i)
            it = QTableWidgetItem(ov)
            it.setForeground(QColor(OVERALL_COLOR.get(ov, "#888888")))
            if (m := st.get("open")) and m[0] == "error":
                it.setToolTip(m[1])
            self.table.setItem(row, 7, it)
            counts["ok" if ov in ("сохранено", "проверено") else "err" if ov.startswith("ошибка") else "pending"] += 1
            if i in selected:
                self.table.selectionModel().select(self.table.model().index(row, 0),
                                                   QItemSelectionModel.Select | QItemSelectionModel.Rows)
        self.cards["total"].setText(str(len(self.recs)))
        for k in ("pending", "ok", "err"):
            self.cards[k].setText(str(counts[k]))
        self.apply_filter()

    def overall(self, erp_id: str) -> str:
        if erp_id in self.errors:
            return "ошибка в анкете"
        steps = list(runner.plans(self.recs[erp_id]))
        if not steps:
            return "анкета пустая"
        st = self.status.get(erp_id, {})
        got = [st.get(s, (None,))[0] for s in steps]
        if "error" in got or st.get("open", (None,))[0] == "error":
            return "ошибка"
        if all(g in runner.DONE for g in got):
            return "сохранено"
        if all(g in runner.DONE + ("dry-ok",) for g in got):
            return "проверено"
        return "ожидает"

    def apply_filter(self) -> None:
        q = self.search.text().strip().lower()
        want = self.status_filter.currentText()
        for row in range(self.table.rowCount()):
            text = f"{self.table.item(row, 0).text()} {self.table.item(row, 1).text()}".lower()
            self.table.setRowHidden(row, bool(q and q not in text) or (want != "все" and self.table.item(row, 7).text() != want))

    def selected_ids(self) -> list[str]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.table.item(r, 0).text() for r in rows if self.table.item(r, 0)]

    def _show_row_errors(self) -> None:
        ids = self.selected_ids()
        if len(ids) != 1:
            self.err_view.setPlainText(f"Выбрано: {len(ids)}" if ids else "")
            return
        i = ids[0]
        lines = [f"ID {i}: " + ("ошибок в анкете нет ✓" if i not in self.errors else "")]
        lines += [f"  - {e}" for e in self.errors.get(i, [])]
        lines += [f"  {runner.STEP_TITLES.get(s, s)}: {STATUS_RU.get(st, st)} {msg}" for s, (st, msg) in self.status.get(i, {}).items()]
        self.err_view.setPlainText("\n".join(lines))

    # ---- students
    def _add_student(self) -> None:
        dlg = AddStudentDialog(self, self.con)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            if not store.add_student(self.con, dlg.erp_id.text(), dlg.fio.text(), dlg.tpl.currentData()):
                QMessageBox.information(self, "Ученик", "Такой ERP ID уже есть.")
        except ValueError as e:
            QMessageBox.warning(self, "Ученик", str(e))
            return
        self.refresh()
        self._open(dlg.erp_id.text().strip())

    def _open_selected(self) -> None:
        ids = self.selected_ids()
        if len(ids) == 1:
            self._open(ids[0])

    def _open(self, erp_id: str) -> None:
        if erp_id in self.recs and StudentDialog(self, self.con, erp_id, lookup=self.erp_lookup).exec() == QDialog.Accepted:
            self.log(f"ID {erp_id}: анкета сохранена в приложении")
            self.refresh()

    def _delete_selected(self) -> None:
        ids = self.selected_ids()
        if not ids or self.running:
            return
        if QMessageBox.question(self, "Удалить", f"Удалить из приложения анкеты учеников: {len(ids)}?\n"
                                "В ERP ничего не удаляется. Перед удалением будет сделана резервная копия.") != QMessageBox.Yes:
            return
        store.backup(self.con, force=True)
        for i in ids:
            store.delete_student(self.con, i)
        self.log(f"Удалено из приложения: {len(ids)}")
        self.refresh()

    def _find_in_erp(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Найти в ERP")
        form = QFormLayout(dlg)
        q = QLineEdit()
        form.addRow("Фамилия или имя", q)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() == QDialog.Accepted and q.text().strip():
            self._erp_lookup("find", lambda page, s=q.text().strip(): erp.find_students(page, s))

    def _unfilled_from_erp(self) -> None:
        self._erp_lookup("unfilled", erp.unfilled_students)

    def _erp_lookup(self, tag: str, fn) -> None:
        if self.running:
            QMessageBox.information(self, "ERP", "Дождитесь окончания заполнения.")
            return
        self.log("Поиск в ERP (только чтение)…")
        self.worker.call(tag, fn)

    def erp_lookup(self, title: str, fn, callback) -> None:
        """Read-only ERP lookup in the browser thread; callback(result) or callback(None) on failure."""
        if self.running:
            QMessageBox.information(self, "ERP", "Дождитесь окончания заполнения.")
            callback(None)
            return
        self._lookup_n += 1
        tag = f"lookup{self._lookup_n}"
        self._callbacks[tag] = callback
        self.log(f"{title}: ERP (только чтение, ничего не сохраняется)…")
        self.worker.call(tag, fn)

    @Slot(str, object)
    def _on_result(self, tag: str, value) -> None:
        if tag in self._callbacks:
            cb = self._callbacks.pop(tag)
            if isinstance(value, Exception):
                self.log(f"Поиск в ERP не удался: {type(value).__name__}")
                QMessageBox.warning(self, "ERP", f"Поиск в ERP не удался: {type(value).__name__}. Попробуйте ещё раз.")
                value = None
            else:
                self.log(f"Найдено в ERP: {len(value)}")
            cb(value)
            return
        if isinstance(value, Exception):
            QMessageBox.warning(self, "ERP", f"Не удалось: {type(value).__name__}")
            return
        title = "Результаты поиска в ERP" if tag == "find" else "Незаполненные «Qoʻshimcha maʻlumotlar» в ERP"
        dlg = PickStudentsDialog(self, title, value, set(self.recs))
        if dlg.exec() == QDialog.Accepted:
            added = sum(store.add_student(self.con, i, fio) for i, fio in dlg.picked())
            self.log(f"Добавлено учеников: {added}")
            self.refresh()

    def _backup(self) -> None:
        dst = store.backup(self.con, force=True)
        self.log(f"Резервная копия: {dst}")
        QMessageBox.information(self, "Резервная копия", f"Сохранено:\n{dst}")

    # ---- run
    def start(self, ids: list[str]) -> None:
        if self.running:
            return
        if not ids:
            QMessageBox.information(self, "Запуск", "Некого запускать: выберите учеников в таблице.")
            return
        self.refresh()
        bad = [i for i in ids if i in self.errors]
        recs = [self.recs[i] for i in ids if i in self.recs and i not in self.errors]
        if bad:
            self.log(f"Пропущены из-за ошибок в анкете: {', '.join(bad)}")
        if not recs:
            QMessageBox.warning(self, "Запуск", "У выбранных учеников есть ошибки в анкете — откройте анкету и исправьте.")
            return
        dry = self.dry_box.isChecked()
        if not dry and QMessageBox.question(
                self, "Рабочий режим",
                f"Рабочий режим: учеников {len(recs)}.\nПеред КАЖДЫМ сохранением будет отдельный вопрос.\nПродолжить?") != QMessageBox.Yes:
            return
        store.backup(self.con)
        self._set_running(True)
        self.log(f"Старт: учеников {len(recs)}, режим: {'ПРОБНЫЙ' if dry else 'РАБОЧИЙ'}")
        self.worker.submit(recs, dry)

    def request_stop(self) -> None:
        self.worker.stop_flag.set()
        self.stop_btn.setEnabled(False)
        self.log("Остановка запрошена: текущая форма закроется без сохранения, дальше — стоп")

    def _set_running(self, on: bool) -> None:
        self.running = on
        for w in (self.run_sel, self.run_all, self.run_err, self.dry_box, self.connect_btn):
            w.setEnabled(not on)
        self.stop_btn.setEnabled(on)

    @Slot(str, str)
    def _on_current(self, erp_id: str, step: str) -> None:
        self.now_lbl.setText(f"ID {erp_id} · {runner.STEP_TITLES.get(step, step)}" if erp_id else "Ожидание")

    @Slot(int, int)
    def _on_progress(self, i: int, n: int) -> None:
        self.bar.setMaximum(max(n, 1))
        self.bar.setValue(i)
        self.bar.setFormat(f"{i} / {n}")

    @Slot(str, str, list)
    def _on_ask(self, erp_id: str, title: str, changed: list) -> None:
        if self.dry_box.isChecked():  # never offer save in dry-run
            self.worker.answer("skip")
            return
        self.log(f"ID {erp_id} · {title}: ожидание подтверждения")
        QApplication.alert(self)
        dlg = ConfirmDialog(self, erp_id, title, changed)
        dlg.exec()
        self.log(f"ID {erp_id} · {title}: решение — {dict(save='сохранить', skip='пропустить', stop='остановить')[dlg.choice]}")
        if dlg.choice == "stop":
            self.worker.stop_flag.set()
        self.worker.answer(dlg.choice)

    @Slot(bool)
    def _on_finished(self, ok: bool) -> None:
        self._set_running(False)
        self.refresh()
        self.log("Готово" if ok else "Выполнение остановлено")

    def _update_mode(self) -> None:
        dry = self.dry_box.isChecked()
        self.mode_banner.setObjectName("bannerDry" if dry else "bannerLive")
        self.mode_banner.setText("ПРОБНЫЙ РЕЖИМ — формы заполняются и проверяются, но в ERP НЕ сохраняются. "
                                 "Чтобы сохранять — снимите галочку «Пробный режим» внизу окна." if dry
                                 else "РАБОЧИЙ РЕЖИМ — перед каждым «Saqlash» программа спросит подтверждение")
        repolish(self.mode_banner)

    @Slot(str)
    def log(self, msg: str) -> None:
        self.log_view.appendPlainText(f"{datetime.now():%H:%M:%S}  {msg}")

    # ---- theme
    def toggle_theme(self) -> None:
        self.dark = not self.dark
        self.theme_btn.setText("Светлая тема" if self.dark else "Тёмная тема")
        self.apply_theme()

    def apply_theme(self) -> None:
        bg, fg, card, alt, border = (("#1e1f22", "#e6e6e6", "#2b2d31", "#26282c", "#3a3c42") if self.dark
                                     else ("#f6f7f9", "#1f2328", "#ffffff", "#f0f2f5", "#d8dce2"))
        pal = QPalette()
        for role, c in ((QPalette.Window, bg), (QPalette.WindowText, fg), (QPalette.Base, card), (QPalette.AlternateBase, alt),
                        (QPalette.Text, fg), (QPalette.Button, card), (QPalette.ButtonText, fg), (QPalette.ToolTipBase, card),
                        (QPalette.ToolTipText, fg), (QPalette.PlaceholderText, "#8a8f98"), (QPalette.Highlight, "#3a7bd5"),
                        (QPalette.HighlightedText, "#ffffff")):
            pal.setColor(role, QColor(c))
        QApplication.instance().setPalette(pal)
        QApplication.instance().setStyleSheet(f"""
            QWidget {{ font-size: 13px; }}
            #card {{ background: {card}; border: 1px solid {border}; border-radius: 8px; }}
            #cardValue {{ font-size: 22px; font-weight: 600; }}
            #cardTitle, #muted {{ color: #8a8f98; }}
            QPushButton {{ padding: 6px 14px; border: 1px solid {border}; border-radius: 6px; background: {card}; }}
            QPushButton:disabled {{ color: #8a8f98; }}
            QPushButton#primary {{ background: #3a7bd5; color: white; border: none; }}
            QPushButton#danger {{ background: #d64545; color: white; border: none; }}
            QPushButton#primary:disabled, QPushButton#danger:disabled {{ background: {border}; color: #8a8f98; }}
            QTableWidget, QPlainTextEdit, QLineEdit, QComboBox, QListWidget {{ border: 1px solid {border}; border-radius: 6px; padding: 2px; }}
            QGroupBox {{ border: 1px solid {border}; border-radius: 8px; margin-top: 14px; padding-top: 8px; font-weight: 600; }}
            QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}
            #errors {{ color: #d64545; }}
            #ok {{ color: #2e9d5b; font-weight: 600; }}
            #warn {{ color: #c08a1e; font-weight: 600; }}
            #bannerDry {{ background: #3a7bd5; color: white; padding: 6px; border-radius: 6px; font-weight: 600; }}
            #bannerLive {{ background: #c0392b; color: white; padding: 6px; border-radius: 6px; font-weight: 600; }}
        """)

    def closeEvent(self, e) -> None:
        if not self.templates.confirm_leave():
            e.ignore()
            return
        if self.running and QMessageBox.question(self, "Выход", "Идёт заполнение. Остановить (без сохранения текущей формы) и выйти?") != QMessageBox.Yes:
            e.ignore()
            return
        self.worker.shutdown()  # closes only the program's own Chromium window, never the user's Chrome
        self.thread.quit()
        e.accept()
        if not self.thread.wait(3000):
            # ponytail: worker stuck inside Playwright (login wait / 15 s timeout) can't be interrupted from here.
            # Hard exit is safe: progress is committed per form, an unconfirmed form is never saved,
            # and the Playwright driver takes its Chromium down with it.
            os._exit(0)


def run() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    w = MainWindow()
    w.show()
    return app.exec()
