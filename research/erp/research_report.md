# ERP.MAKTAB.UZ — отчёт об исследовании форм (Этап 1)

Дата: 2026-12-13. Метод: живой DOM через Chrome DevTools, авторизация выполнена пользователем вручную.
Данные ERP **не изменялись**: `Saqlash` ни разу не нажимался, после экспериментов состояние форм сверено SHA-256-хэшем.

## 1. Окружение и доступ

| Пункт | Результат |
|---|---|
| Доступность | `https://erp.maktab.uz/` — 200, SPA (Vue 2) |
| UI-стек | CoreUI (sidebar) + bootstrap-vue (модалки, табы; id `__BVID__N` нестабильны) + vue-select (`.v-select`) + собственный `vselect2` (удалённый поиск) |
| API | `erp-api.maktab.uz` (отдельный хост) |
| Авторизация | `/user/login`, CAPTCHA не обнаружена. Сессия хранится в профиле браузера → Playwright persistent context подходит |
| Python | 3.12.10; установлены pydantic, SQLAlchemy, requests, pytest. **Не установлены**: playwright, PySide6, openpyxl, bs4 (установка была отклонена — нужно согласие) |

## 2. Навигация (проверена)

1. Sidebar → `Foydalanuvchilar maʼlumotnomasi` → `O'quvchi` = `/PersonalInfo/Student`
2. Поле `Qidirish` (внутри `.c-main`; в sidebar есть второе поле с тем же placeholder!) → кнопка `Qidirish`
3. Строка результата → `a:has(svg.bi-pencil)` → `/PersonalInfo/Student/edit/id={ERP_ID}`
4. Вкладка (`a[role=tab]`) **`Qarindoshlari`** (не секция, а таб) → строки `Ota`/`Ona` → `svg.bi-pencil` → модалка `#RelativeFormModal`
5. Кнопка `O'quvchi kartochkasiga o'tish` → `/StudentReports/StudentCard?docseries&docnumber&dateofbirth` (**URL содержит ПДн — не логировать**)
6. Кнопка `Qoʻshimcha maʻlumotlar` → блок заменяется на месте (без модалки), режим просмотра; `O‘zgartirish` → режим редактирования + `Saqlash`

## 3. Формы

### 3.1 Ota / Ona — `relatives_father.json`, `relatives_mother.json`
Структура **идентична** (один компонент). 18 полей, 4 блока:
- **Asosiy**: Millatlar* (185), Fuqaroligi* (256), Telefon raqami (маска `+998-(__)___-__-__`), Holati* (3), Vafot etgan (checkbox)
- **Yashash joyi**: Davlat* (256) → Viloyat* (14) → Tuman* → Mahalla (формат `код-СТИР-название`), Manzil* (text)
- **Ta'lim**: Ta'lim turi (5) · Tashkilot turi · **Tashkilot nomi** (удалённый поиск) · Darajasi · Mutaxassisligi · Ta'lim shakli · Diplom turi (2)
- **F.I.Sh / JSHSHIR / дата рождения** — только чтение (из E-GOV), автоматизации не подлежат

### 3.2 Qoʻshimcha maʻlumotlar — `student_additional_info.json`
19 полей в 6 секциях: 18 vue-select + 1 text (`Oiladagi bolalar soni`). Все варианты получены полностью (2–18 на поле). Звёздочек обязательности нет; серверная валидация не проверялась (потребовала бы `Saqlash`).

## 4. Зависимости между полями

- `Davlat → Viloyat → Tuman → Mahalla` — каскад.
- ~~Образование родителя: смена `Ta'lim turi` не меняет списки~~ — **ИСПРАВЛЕНО в Phase 2**: вывод был ошибочным (выбор делался mousedown, который в vue-select не выбирает). Верно: `Ta'lim turi → Tashkilot turi, Darajasi`; `Tashkilot turi → institutionTypeId → Tashkilot nomi`; `Tashkilot nomi → Mutaxassisligi`. См. `dependent_fields.json`.
- `Tashkilot nomi` ищет по реестру ERP: `GET erp-api.maktab.uz/mvdiplom/InstitutionOldNames/GetAllInstitutionOld?PageLimit=50&Search=…&offset=…&institutionTypeId=…` — постраничный виртуальный список (`.vselect2__option`).

## 5. Ключевые выводы для проектирования

1. **Справочник учреждений строить из реестра ERP**: название должно совпадать с тем, что ERP предлагает в `Tashkilot nomi`, иначе выбор невозможен. Внешние госреестры — вторичный источник для RU/UZ-синонимов и поиска.
2. **Штатный массовый импорт существует** (`/PersonalInfo/Student` → карточка `Import`, `Fayl biriktirish`). Формат не исследован. Если он покрывает родителей/доп. сведения — это надёжнее браузерной автоматизации. Проверить до разработки автозаполнения.
3. Готовая очередь работы: фильтр `Qo‘shimcha ma’lumotlar to‘ldirilmagan` на странице списка.
4. Стабильный ключ ученика — ERP `ID` из таблицы/URL, а не ФИО.
5. Автоматизация: локатор `label` → ближайший `.v-select`; перед открытием `scrollIntoView` (модалка скроллится); выбор — **click** по `li.vs__dropdown-option` (mousedown не выбирает — исправлено в Phase 2); **никогда не слать Escape** — закрывает модалку целиком.
6. Отмена без сохранения: модалка родителя — `Orqaga` (проверено); доп. сведения — перезагрузка страницы (кнопки отмены нет, проверено).

## 6. Повторяющиеся поля
См. `field_mapping.json → repeated_fields`: Ota = Ona; общий список стран (Fuqaroligi/Davlat); Millatlar как у ученика; каскад адреса; 5 полей «qiyinchiliklar» с одинаковой шкалой. Из 37 редактируемых полей ~22 подходят под шаблон.

## 7. Инциденты с персональными данными
- Дважды в ответ исследовательского скрипта (в контекст ассистента) попали ФИО ученика/отца и название школы — из заголовков страницы. В файлы **не записаны**; фильтры ужесточены.
- Сырые дампы с зависимыми списками (по ним восстанавливается образование/район родителя) **удалены**. Итоговые JSON проверены grep-ом на известные ПДн-строки — чисто.
- Скриншоты и полные DOM-снимки не делались.

## 8. Не сделано / открытые вопросы
- Полные списки `Tuman`, `Mahalla`, `Tashkilot turi`, `Darajasi`, `Mutaxassisligi`, `Ta'lim shakli` — зависимые; без выбора другого учреждения/региона не собрать. Предлагаю собирать на тестовой записи или перебором в несохраняемой форме.
- Поиск в `Tashkilot nomi` синтетическим `input`-событием не дал результатов — нужен реальный ввод с клавиатуры (Playwright `press_sequentially`).
- Формат штатного импорта.
- Обязательность полей «Qoʻshimcha maʻlumotlar» на сервере.
- Вкладка ученика `Yashash manzili *` (место проживания) не исследовалась — в задании не было, но это «индивидуальное» поле.

## Файлы
`student_search.json`, `relatives_father.json`, `relatives_mother.json`, `student_additional_info.json`, `field_mapping.json`, `tools/extract_fields.js` (экстрактор структуры без значений), `tools/build_research_json.py`.
