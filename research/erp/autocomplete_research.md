# Tashkilot nomi — исследование автодополнения (Phase 2, 2026-12-13)

## 1. Элемент

Собственный компонент `vselect2` (не vue-select):

```
div.vselect2
  div.vselect2__control            ← mousedown открывает/закрывает
    input.vselect2__search[type=text][placeholder="Quyidagilardan tanlang..."][autocomplete=off]
    button.vselect2__clear[aria-label=clear]
    span.vselect2__arrow(--up)
  div.vselect2__dropdown           ← есть только когда открыт
    div.vue-recycle-scroller.vselect2__list   ← виртуальный список (~14 узлов в DOM, высота пункта 34px)
      div.vue-recycle-scroller__item-view > div.vselect2__option(--highlighted|--selected)
```

Props (из кода): `serverFilter`, `hasMore`, `loading`; события `input`, `search`, `load-more`.

## 2. Почему в Phase 1 поиск «не работал»

Не из-за синтетических событий. Блок образования — **список дипломов**, каждый в свёрнутом `.collapse` (заголовок `.diplom-head`). Свёрнутый `input` имел ширину 0 → `focus` не открывал dropdown. После раскрытия (клик по `.diplom-head`) всё работает.

## 3. Механизм (исходник компонента + наблюдение)

| Событие | Поведение |
|---|---|
| `focus` на input | `openDropdown()` → сразу запрос первой страницы без `Search` |
| `input` | `onSearchInput` → **debounce 350 мс** → emit `search` → `GET .../GetAllInstitutionOld?PageLimit=50&Search=<q>&offset=0&institutionTypeId=<id>` |
| прокрутка до конца | `load-more` → следующая страница `offset+50` (наблюдалось: offset 0 и 50 подряд) |
| `ArrowDown` / `ArrowUp` | перемещение подсветки (если закрыт — открывает) |
| `Enter` | выбрать подсвеченный |
| click по `.vselect2__option` | выбрать |
| mousedown вне компонента | закрыть |
| **`Escape`** | `close + blur` **без stopPropagation** → всплывает в bootstrap-vue модалку и **закрывает её**. Не использовать. |

- Время ответа API ~35 мс; задержка от последней клавиши ≈ 350 мс + сеть.
- Реальный ввод с клавиатуры (CDP key events = эквивалент Playwright `press_sequentially`) — **работает**: «Toshkent» → ~80 результатов (2 страницы) для `institutionTypeId` текущего диплома.
- `institutionTypeId` берётся из выбранного `Tashkilot turi` (см. `dependent_fields.json`).
- После выбора учреждения: `GET /mvdiplom/Speciality/GetAll?institutionId=<id>` → заполняется `Mutaxassisligi` (пример: ~60 вариантов). Наблюдение: отображаемый текст поля после выбора кликом в тесте не обновился — **проверить в Playwright** (возможно, Enter надёжнее).

## 4. Рецепт для Playwright (не запускался — Playwright не установлен)

```python
item = <контейнер диплома>                            # ponytail: точный селектор уточнить при реализации
item.locator(".diplom-head").click()                  # раскрыть, если свёрнут
inp = item.locator(".vselect2__search")
inp.click()                                           # focus → открывает список
inp.fill("")
with page.expect_response(lambda r: "GetAllInstitutionOld" in r.url and "Search=" in r.url):
    inp.press_sequentially(query, delay=40)
item.locator(".vselect2__option", has_text=exact_name).first.click()   # или ArrowDown+Enter
page.wait_for_response(lambda r: "Speciality/GetAll" in r.url)
# проверка: прочитать отображаемое значение и сравнить с exact_name
```

Список виртуальный: нужный пункт может отсутствовать в DOM, пока не прокручен. Искать **точным длинным запросом**, чтобы результат попал в первые ~14 строк.

## 5. Следствия для справочника учреждений
- Имена должны совпадать с реестром ERP (`InstitutionOldNames`) символ в символ, включая опечатки реестра (наблюдались «pedagokika», «Yangijbod»/«Yangiobod» как отдельные записи, «yuti»).
- Реестр разбит по `institutionTypeId` → хранить тип учреждения в терминах ERP.
