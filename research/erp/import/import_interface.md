# ERP Import — исследование интерфейса (Phase 2, 2026-12-13)

**Итог: штатный импорт через интерфейс недоступен. Шаблона нет. Предпросмотра нет. Импорт не запускался, файлы не загружались.**

## 1. Что есть в DOM страницы `/PersonalInfo/Student`

Скрытая модалка CoreUI `CModal` с заголовком `Import`:

```html
<input type="file" id="file" accept=".xls, .xlsx" class="custom-file-input">   <!-- b-form-file -->
<label for="file" data-browse="Fayl biriktirish">Fayl biriktirish</label>
<footer><button class="btn btn-primary"><svg class="bi-cloud-arrow-up"/> Fayl biriktirish</button></footer>
```

- Форматы: `.xls`, `.xlsx` (атрибут `accept`), один файл.
- Кнопки/ссылки скачивания шаблона: **нет**.
- Предпросмотр/валидация до отправки: **нет** (кнопка сразу отправляет файл).

## 2. Модалку нельзя открыть штатно — доказательство из кода

Исходник компонента списка (`/assets/index-B71HuFxk.js`, публичный статический бандл):

```js
ImportModal = d(!1)                          // ref(false)
...
i("CModal",{attrs:{title:e.t("Import"), show:e.ImportModal}}, ...)
...
function Ce(){ k.value=!0; const r=new FormData; r.append("excelfile", I.value);
  h.ImportFromExcel(r).then(()=>{ k.value=!1, $.value=!1, alert(s("ImportOnQueue")), m(),
     window.location.assign("/StudentManagement/ImportDocument"), I.value=null }) ... }
```

- `ImportModal` создаётся как `false` и в коде **только сбрасывается в `false`**; присваивания `true` нет ни в одном обработчике. Видимых кнопок «Import» нет (проверены тулбар, dropdown `Chop qilish`, `Yaratish`).
- Вывод: функция отключена в UI. Открыть её можно только вмешательством в состояние Vue — это обход интерфейса, **не делалось**.

## 3. Серверная часть (только чтение кода, запросы не отправлялись)

| Метод сервиса | Endpoint | Использование в UI |
|---|---|---|
| `ImportFromExcel(formData)` | `POST /Person/ImportFromExcel` (поле `excelfile`) | только из недоступной модалки |
| `PrintTemplate()` | `GET /Person/PrintTemplate` | **нигде не вызывается** в загруженных компонентах |

- Импорт асинхронный: ответ — «Sizning faylingiz import uchun navbatga qo'yildi», затем переход на журнал.
- Возможный шаблон `/Person/PrintTemplate` существует только как метод API. Прямой вызов = внутренний API вместо штатного интерфейса → **не вызывался**.

## 4. Журнал импорта `/StudentManagement/ImportDocument` («Yuklangan fayllar»)

- Маршрут существует, в меню не выведен.
- Колонки: `Amallar, ID, Fayl nomi, Xujjatlar soni, Mazmuni, Natija, Boshlanish, Tugashi, Jadval nomi, Holati`.
- Записей для этой школы: **0** («Hech narsa topilmadi»).
- Действие по строке (из кода): скачать загруженный файл (`/ImportDocument/GetImportedFile`).
- Колонка `Jadval nomi` указывает, что один импорт пишет в одну таблицу БД.

## 5. Не установлено

- Колонки шаблона, типы, правила — определяются только на сервере.
- Поддерживаемые категории данных — фактических доказательств нет. Имя `/Person/...` указывает на сущность Person (основные сведения) — это **предположение**.
