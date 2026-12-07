# AHAWR board run-mission report

## Что сделано

- Функция: на карточке канбана две кнопки — **Run next** (миссия встаёт на позицию 0 `board.queue` через `store.move_queue`, ничего не запускает) и **Run now** (то же, плюс постановка действия `resume` в ops, если ничего не запущено; если миссия уже идёт — ничего не останавливается, ответ `after_running` с предложением `pause_at_boundary`). Источник: `ahawr-runner/docs/board-run-mission.md` («What the buttons do»), `CHANGELOG.md:128-140`.
- Маршруты: `POST /api/board/missions/{id}/run-next` и `/run-now` (`board_api.py:1945`, `board_api.py:1961`); правила допуска — `board_run_mission.py` (`mission_run_eligibility`, коды `disabled`, `failed_without_retry`, `running`, `completed`).
- Флаг: `run_mission_from_card` (`features_defaults.json:32-34`). Исходно (1.2.000) был выключен по умолчанию; **сейчас в файле дефолтов `"enabled": true`** (`features_defaults.json:33`; тест закрепляет его в `ON_BY_DEFAULT`, `tests/test_features_config.py:87`, пометка «operator 2026-11-17»; `CHANGELOG.md:74`). При выключенном флаге оба маршрута отвечают 404 как несмонтированные (`board_api.py:1942-1970`, `docs/board-run-mission.md`).
- Дополнительно в рабочем дереве есть правка флага `queue_container` (default `false`, `features_defaults.json:35-36`) — к этой миссии не относится.

## Изменённые файлы

Источник: `git status --short` и `git diff --stat` (14 файлов, 1135 вставок, 28 удалений). Файлы миссии со статусом `M`/`??`:

- `ahawr-runner/src/ahawr_runner/board_run_mission.js` — M, 87 строк (кнопки, подтверждение, повтор запроса без устаревшей версии при 409);
- `ahawr-runner/src/ahawr_runner/board_actions.js` — M, 11 строк (`stopAtTaskBoundary` `:246-254`, подключение в `attachRunButtons` `:267-268`);
- `ahawr-runner/src/ahawr_runner/board.css` — M, 3 строки (`.qrun`, `.qact-run-next:disabled`, `:650-652`);
- `ahawr-runner/src/ahawr_runner/features_defaults.json` — M, 3 строки (флаг `queue_container`, `:34-36`; флаг `run_mission_from_card` уже в `:32-34` из прежнего коммита);
- `ahawr-runner/tests/board_run_mission.test.js` — M, 180 строк; `ahawr-runner/tests/board_view_kanban.test.js` — M, 46; `ahawr-runner/tests/board_features.test.js` — M, 6;
- `ahawr-runner/tests/test_features_config.py` — M, 26 (`test_queue_container_is_a_flag_default_off_and_turns_on`, `:291`); `ahawr-runner/tests/fixtures/features_pinned.json` — M, 482; `ahawr-runner/tests/test_queue_board.py` — M, 4; `ahawr-runner/tests/test_board_agent.py` — M, 302;
- `ahawr-runner/tests/test_board_agent_publish.py`, `ahawr-runner/tests/test_board_agent_runtime.py` — `??` (новые);
- `ahawr-runner/docs/board-run-mission.md` — `??` (новая заметка); `ahawr-runner/README.md` — M, 2 строки (ссылка на неё, `:517`);
- `CHANGELOG.md` — M, 10 строк (запись 1.4.600, `:8-18`); `ROADMAP.md` — M, 1 строка (`:197`);
- QA-сценарии, все `??`: `ahawr-runner/qa/scenarios/board-run-mission.yaml`, `-click.yaml`, `-completed.yaml`, `-disabled.yaml`, `-readonly.yaml`;
- этот отчёт `reports/ahawr-board-run-mission-report-ru.md` — M.
- Без изменений в `git status` (закоммичены ранее, коммиты `66cc181`, `6ca35b4`): `board_run_mission.py`, `board_api.py`, `dashboard.py`, `features_config.py`, `tests/test_board_run_mission.py`.
- Остальные `M`-файлы в `git status` (`evals/worker-suite/…`, `docs/*`, `docs/retrieval/…`, `reports/dub-ui/` и др.) — другие миссии, к этой не относятся. Часть из перечисленных выше тестовых файлов (`test_board_agent*.py`, `test_queue_board.py`, `features_pinned.json`) в дереве правилась и другими задачами; отнесение к миссии — по `git status`, не по авторству.

## Проверки

Из раздела «Итоговые проверки» (запуск T022 из `ahawr-runner/`, код не менялся):

- `pytest tests/test_board_run_mission.py -q --no-cov -k flag_off` → «1 passed, 30 deselected in 1.96s»
- то же `-k run_next` → «12 passed, 19 deselected in 6.73s»; `-k run_now` → «10 passed, 21 deselected in 5.06s»
- весь файл → «31 passed in 10.71s»
- `node --test tests/board_run_mission.test.js` → «# tests 21», «# pass 21», «# fail 0»
- `node --test tests/board_i18n.test.js` → «# pass 1», «# fail 0»
- ruff: `board_run_mission.py`, `tests/test_board_run_mission.py`, `dashboard.py`, `features_config.py` → «All checks passed!»; `board_api.py` 29 → «Found 28 errors.» (не выросло)
- mypy: `board_run_mission.py` → «Success: no issues found in 1 source file»; `board_api.py` 16 → «Found 16 errors in 1 file (checked 1 source file)» (как в базе)
- `git diff --check` → exit 0 (только предупреждения «LF will be replaced by CRLF»).

## Не выполнялось и почему

- `pytest tests/test_board_i18n.py` — файла нет («ERROR: file or directory not found»); паритет i18n проверен node-тестом.
- `ruff`/`mypy` на `tests/test_features_config.py` — не гонялись (не относится к run-mission).
- Прогон в браузере на живом стеке и применение на реальной системе — не выполнялись: это шаг оператора (в задачах миссии запуск стека не предусмотрен; QA-сценарии `qa/scenarios/board-run-mission*.yaml` написаны, результата их запуска в отчёте нет).
- Подъём версии — не делался: `pyproject.toml` и `api.py` остаются `1.4.500`, запись 1.4.600 в `CHANGELOG.md:8-18` объявляет следующий номер, поднять версию должен оператор.
- Полный pytest-сьют и полный node-сьют — не запускались (только затронутые файлы).
- Установка/перезапуск контейнеров — не делалась (запрещено правилами репозитория).

## Открытые риски

- Флаг `run_mission_from_card` сейчас ON по умолчанию в файле дефолтов, хотя правило репозитория требует OFF для новой функции; решение оператора от 2026-11-17 (`tests/test_features_config.py:87`). Поведение «флаг выключен — байт-в-байт без изменений» держится только при ручном выключении.
- `PgBoardStore.move_queue` (`board_pg.py:1069`) сам running не сторожит: защита только в `mission_run_eligibility`.
- Допуск при отсутствии статуса Live State идёт по `review_status` текущего задания (shortcut, раздел T008).
- `expected_version` в `run_next` по умолчанию `None`; при устаревшей версии UI повторяет запрос без неё (`CHANGELOG.md:47`), что смягчает конфликт 409.
- В `git status` смешаны правки нескольких миссий; перед коммитом файлы миссии надо отобрать вручную.

### Критерии приёмки миссии

1. **Флаг выключен — канбан и API без изменений — выполнен.** «1 passed, 30 deselected in 1.96s» (`-k flag_off`); код: `board_api.py:1942-1970` (404 при выключенном флаге). Оговорка: дефолт флага теперь ON (`features_defaults.json:33`), а не OFF.
2. **Run next: позиция 0 через метод store, остальные позиции сохранены, 403 без `X-AHAWR-Dashboard` и на read-only порту — выполнен.** «12 passed, 19 deselected in 6.73s» (`-k run_next`).
3. **Run now: при простое один раз вызывает `resume`, при работающей миссии возвращает ответ «после текущей» и ничего не останавливает — выполнен.** «10 passed, 21 deselected in 5.06s» (`-k run_now`).
4. **Кнопки на карточке только в открытых колонках, отключены с причиной, через шаг подтверждения — выполнен (по node-тесту, без браузера).** `node --test tests/board_run_mission.test.js` → «# tests 21», «# pass 21», «# fail 0».
5. **Паритет i18n — выполнен частично.** Названная проверка `tests/test_board_i18n.py` не существует: «ERROR: file or directory not found: tests/test_board_i18n.py». Паритет проверен node-тестом `tests/board_i18n.test.js` → «# pass 1», «# fail 0».
6. **ruff/mypy без новых ошибок, `git diff --check` чист, документация, CHANGELOG и ROADMAP и этот отчёт обновлены — выполнен.** `board_api.py`: ruff 29 → «Found 28 errors.», mypy 16 → «Found 16 errors in 1 file (checked 1 source file)»; `git diff --check` → exit 0; документы: `ahawr-runner/docs/board-run-mission.md`, `CHANGELOG.md:8-18`, `ROADMAP.md:197`. Оговорка: ruff/mypy на `tests/test_features_config.py` не запускались.

---

# Приложение: исследование и промежуточные результаты

## Исследование: хранилище очереди

- `PgBoardStore.move_queue(self, mission_id: str, to_position: int, expected_version: str | None) -> list[QueueEntry]` — `board_pg.py:1069`. `target = max(0, min(to_position, n - 1))` (`board_pg.py:1088`): `to_position=0` ставит миссию первой, остальные позиции сдвигаются через `_shift_positions` (`board_pg.py:985`) с парковкой в отрицательные числа, чтобы не было конфликта первичного ключа. Возврат — очередь после изменения через `_queue_audit("queue move", before)` (`board_pg.py:937`, `board_pg.py:1105`).
- Абстрактная сигнатура `BoardStore.move_queue` — `board.py:411`: «позиции остаются contiguous».
- `InMemoryBoardStore.move_queue(self, mission_id, to_position, expected_version) -> list[QueueEntry]` — `board.py:1065`: удаляет id из `_queue_order` и вставляет в `max(0, min(to_position, len(self._queue_order)))` (`board.py:1074-1076`), возвращает `list[QueueEntry]`.
- `add_queue(self, mission_id, expected_version, position=None, enabled=True, attempts_per_task=None, retry_failed=False, note=None) -> list[QueueEntry]` — `board_pg.py:997` (абстракция `board.py:389`): `position=0` вставляет в начало, хвост сдвигается `_shift_positions`.
- `board_order.py` работает с порядком задач внутри миссии, а не с очередью: `move_order(order, id_, to_index)` — `board_order.py:64` (возвращает новый список), `try_move(tasks, id_, to_index)` — `board_order.py:93` (возвращает `{"ok", "order"}` или `{"ok": False, "reason", "broken", "group"}`).
- Миссия без строки в очереди: `move_queue` поднимает `KeyError` (`board_pg.py:1083`, `board.py:1071`). В коммите 1.1.300 UI добавил `ensureQueued` (`board_dnd.js`): при отсутствии строки сначала `POST /api/board/queue/add` (`add_queue`), затем перемещение; тест `tests/board_dnd_ensure_queued.test.js`.
- Хранилища тестов: `InMemoryBoardStore` (определён в `board.py:654`; `test_board.py:188`, `test_board.py:193` — `move_queue("m3", 0, None)`); `test_board_pg.py` — фиксированное соединение `FakeConnection`/`FakeCursor` ( shortcut: CTE-перенумерация `remove_queue` не смоделирована, `test_board_pg.py:102`); тесты CLI очереди — HTTP-фикс `FakeBoard` (`test_queue_board.py:373`).

## Исследование: действия ops

- Id действий — каталог `ACTIONS` в `board_ops_actions.py`: `"stop_mission"` (`board_ops_actions.py:104`), `"pause_at_boundary"` («остановка на границе задания») — `board_ops_actions.py:116` с `"requires_boundary": True` (`board_ops_actions.py:119`), `"resume"` — `board_ops_actions.py:130` (`requires_boundary: False`, `repeatable: True`, `board_ops_actions.py:133-134`). Допустимость проверяет `validate_action(name, args)` — `board_ops_actions.py:288`; флаг границы читает `check_boundary` (`board_ops_state.py:181`).
- Исполняет действия хост-агент `data-tables/ops/board_agent.py`: `execute(plan, started_at)` — `board_agent.py:616`; `pause_at_boundary(started_at, now)` — `board_agent.py:585` (дедлайн `PAUSE_DEADLINE_SECONDS` = 8 ч, затем `_kill_chain("queue_chain")`), `resume()` — `board_agent.py:596` (`_process_count("queue_watch_running") > 0` → «уже запущен», иначе `_start_detached(QUEUE_WATCH_COMMAND_LINE)`), таблица обработчиков `HANDLERS` — `board_agent.py:609`.
- Функция spawn: `run_argv(argv)` — `board_agent.py:211` (`subprocess.run`); в тестах исполнитель подменяется фиксированной `subprocess.run`: фиксатур `spawned` — `tests/test_board_agent.py:80-82` (`monkeypatch.setattr(subprocess, "run", guard)`), плюс режим `dry_run()` (`board_agent.py:207`) через env `BOARD_AGENT_DRY` (`test_board_agent.py:242`, `253`: `resume` в dry-режиме пишет `done` без spawn).
- «Миссия сейчас запущена» — из процесса-панели статуса: в JS `board_control_view.js` `const running = !!queue.alive` (`board_control_view.js:55`, из `status.process_panel.queue`); на backend `alive` собирается из снимка `queue_watch` (`board_ops_state.py:130-145`), а граница задания — `at_task_boundary` (`board_ops_state.py:160`): `not queue.alive → True`, иначе хвост `real_queue.log` (`started`/`ended`, `board_agent.py:555-574`).
- Контроль (UI) вызывает действия в `board_control.js`: `PREPARE_URL = "/api/board/ops/commands/prepare"` (`board_control.js:15`), `CONFIRM_URL = "/api/board/ops/commands/confirm"` (`board_control.js:16`); `post()` (`board_control.js:105`) — POST с заголовком `X-AHAWR-Dashboard: 1` и JSON-телом. Функция подтверждения — `onConfirm()` (`board_control.js:137`): тело `{action: sent.action, args: sent.args, token: sent.confirm_token}` (`board_control.js:142`).
- Первый шаг — `onAction(action)` (`board_control.js:113`): `POST /api/board/ops/commands/prepare` с телом `{action, args: {}}` (`board_control.js:116`); если в ответе есть `confirm_token`, действие кладётся в `pending` (метка, последствия, preview) и ждёт `onConfirm` (`board_control.js:117-124`); без токена — сразу «Command queued» и `refresh()`.
- Кнопки в модели: `ACTIONS = ["resume", "pause_at_boundary", "stop_mission", "restart_queue"]` (`board_control_view.js:8`); `buttonsModel(agentAlive, queueRunning, L)` — `board_control_view.js:27`: `resume` недоступен, когда очередь уже запущена (`board_control_view.js:35`), `pause_at_boundary` и `stop_mission` — когда не запущена (`board_control_view.js:36-37`).
- shortcut: агент реализует только `stop_mission`, `pause_at_boundary`, `resume`, `restart_queue` (`IMPLEMENTED_ACTIONS`, `board_agent.py:143`); остальные Whitelisted-действия каталог допускает, но `execute` вернёт `rejected` («not implemented in the agent», `board_agent.py:620-622`).

## Исследование: флаги и проверка версии

- Defaults флагов — JSON-файл `features_defaults.json` рядом с модулем (`features_config.py:8`: `DEFAULTS_PATH = Path(__file__).with_name("features_defaults.json")`); существующий флаг-образец: `"mission_dependencies": {"enabled": false}` (`features_defaults.json:29`). Новый флаг добавляется в этот файл; любой параметр кроме `enabled` обязан иметь запись в `param_minimums` (`features_config.py:51-55`).
- Чтение defaults: `_load_defaults()` возвращает `FEATURE_DEFAULTS, PARAM_MINIMUMS` (`features_config.py:21`, `59`); литерального fallback нет — отсутствующий или битый файл поднимает `ValueError` с причиной (`features_config.py:24-34`).
- Серверный читатель флага: `_feature_enabled(store, mission_id, feature)` — `board_api.py:86-104`: парсит `features_json` из `hermes_config` и `mission_features_json` миссии через `features_config.parse_features` (`features_config.py:143`); при невалидном JSON все флаги остаются выключены (`board_api.py:98-103`).
- Пример использования флага: `dependency_flag = _feature_enabled(store, mission_id, "mission_dependencies")` (`board_api.py:1258`); сборщик движка — `flag_on = _feature_enabled(store, None, "stats_engine_sampler")` (`board_api.py:855`).
- Route features: роутеры висят под `prefix="/api/board"` (`board_api.py:1399`); GET `/api/board/features` (`board_api.py:2325`) отдаёт `features_json`, `version`, `feature_defaults`, `param_minimums`; PUT `/api/board/features` (`board_api.py:2333`); для миссии — GET/PUT `/api/board/missions/{mission_id}/features` (`board_api.py:2399`, `2410`).
- Фронтенд читает флаги через `featuresState(profile, mission)` — `board_mission_save.js:213` (из двух GET-ответов); план сохранения `featuresSavePlan` — `board_mission_save.js:227-232`: `{key: "features_json", url: "/api/board/features", version: state.features_version}`.
- Проверка версии в save-пути: имя поля — `expected_version`; тело `{[f.key]: next, expected_version: f.version}` (`board_mission_save.js:242`); на сервере `store.update_hermes_config(body.get("expected_version"), features_json=text)` (`board_api.py:2341`).
- Helper проверки версии в сторе: `_check_version(kind, key, expected, stored)` — `board.py:691-695`: при расхождении raised `ConflictError` (`board.py:48`); `update_hermes_config` вызывает её перед записью и обновляет `updatedAt` (`board.py:866-877`).
- Обработка конфликта: `_on_conflict` → `_error(exc, "conflict", 409)` (`board_common.py:45-46`), то есть HTTP 409; фронтенд на 409 показывает баннер `conflict.plan_changed` и refresh (`board_mission_save.js:406-408`, `648-649`).
- Отдельные board-флаги (не features) хранит store: `GET /api/board/flags` (`board_api.py:1979`), `POST /api/board/flags/{key}` с тем же `expected_version` (`board_api.py:1985-1989`).

## Исследование: карточка канбана

- Риттер одной карточки: `missionCard(ctx, mission, position)` — `board_view_kanban.js:167` (`grep -n "function missionCard" board_view_kanban.js` → `167:  function missionCard(ctx, mission, position) {`); узел `div.bv-card.kcard` с атрибутами `data-id`, `data-mission-id`, `data-group`, `data-position` (`board_view_kanban.js:176-182`). Вызывается из `queuedColumn` (`:150`, вызов `:152`), `column` (`:224`, вызов `:227`) и `requeue` (`:241`, вызов `:274`).
- Колонки: `const COLUMNS = ["run", "q", "ok", "bad"];` — `board_view_kanban.js:26`; заголовки из i18n: `"st.run":"Running","st.q":"Queued","st.ok":"Completed","st.bad":"Not completed"` (`board_i18n_en.json:3`). Completed — `ok` (`STATE_OF_GROUP.completed → "ok"`, `board_view_kanban.js:22`), сортировка newest-first (`newestFirst`, `:37`, применение `:316`). Управление (drag, кнопки, «новая миссия») открыто только в колонке `q`: `queuedColumn` (`:150`) + `newMissionButton` (`:128`). `disabled → "off"` есть в `STATE_OF_GROUP` (`:24`), но `off` нет в `COLUMNS`: отключённые миссии в канбане не отображаются.
- Точка вставки кнопок: `attachQueuedCards` (`board_view_kanban.js:81-86`, `:84: controls.actions.attachCardActions(card, controls.dnd.DndState.data);`) → `BoardActions.attachCardActions(el, data)` (`board_actions.js:172`), где создаётся `span.qactions` (`board_actions.js:179`) и `el.appendChild(group)` (`board_actions.js:200`), то есть после `dependencyNode(el, mission)` (`board_view_kanban.js:191`). Существующие кнопки: enable/disable (`board_actions.js:185`, `:187`), first/last (`:191-192`), pause/stop (`:194-195`), retry (`:197`), фабрика `mkButton` (`:205`). В `board.css` правил для `.qactions`/`.qact` нет (`grep -n "qact" board.css` — 0 совпадений).
- `review_status`: колонка event-таблицы (`board_pg.py:579`: `f"review_status, review_score, review_reason, review_next_task, "`, и `board_pg.py:867` в `known_event_cols`), читатель `board.py:545-550` (`_latest_review_status`). В DOM карточки этого поля нет: `grep -c "review_status" board_view_kanban.js board_queue.js board_actions.js` → `0`.
- Поле отключённости: `enabled` — `Mission.enabled` (`board.py:76: enabled: bool = True`) и `QueueEntry.enabled` (`board.py:176`), колонка `enabled boolean NOT NULL DEFAULT true` (`board_pg.py:95`); группа `disabled` (`board.py:298`, `:304: groups["disabled"].append(mission.mission_id)`); на фронте читается из очереди (`board_actions.js:181-183`).
- `retry_failed`: `board.py:178: retry_failed: bool = False` (QueueEntry) и `board_pg.py:96: "retry_failed boolean NOT NULL DEFAULT false, note text, "`; на фронте возвращается при постановке в очередь (`board_dnd.js:345`, `:349: mission_id: missionId, enabled: true, retry_failed: true, expected_version: data.version,`).
- «Провалившаяся» миссия: `LiveState.status` `failed`/`stopped` (`board.py:318: elif status in ("failed", "stopped") and _waits_for_retry(`, `:322-323: groups["not_completed"].append(...)`), группа `not_completed` (`board.py:297`); статус задачи — `TaskView.status` `failed` (`board.py:153`).
- Running-маркер: группа `running` из `mission_groups` (`board.py:294: "running": []`, `:310: groups["running"].append(mission.mission_id)`, условие `status == "active" and running` — `:309`); в API — `"state_group": group_of.get(mission.mission_id)` (`board_api.py:2217`); в DOM — `data-group="running"` (`board_view_kanban.js:180`, стиль `board.css:315`).
- Helpers: `esc` — `board_logic.js:23` (`BoardLogic = { esc, ... }`, `:225`, `module.exports` `:228`), импортируется в `board_queue.js:32` с fallback; `fetchJson` определён локально в двух модулях (`board_actions.js:76`, `board_dnd.js:60`), общий GET — `getJSON` в `board.js:40`; `L(key, en, params)` локален в каждом UI-модуле (напр. `board_ready_ui.js:31`), опирается на `BoardI18n.t` (`board_i18n.js:848`). Сам канбан `esc`/`fetchJson`/`L` не использует: текст идёт через `ctx.el(..., {text})` и `ctx.tr` (`board_views.js:206-214`, `tr` — `board_views.js:32`).
- Read-only (порт 8702): сервер решает в `dashboard_auth.py:84` (`request_is_readonly`) и отдаёт `GET /api/ui-mode` → `{"readonly": ...}` (`dashboard.py:294`); браузер ставит `document.documentElement.dataset.readonly = "1"` (`board_readonly.js:49`, подключение `board.html:73`, тот же флаг в `dashboard.html:377`), а `hideWriteControls` (`board_readonly.js:24-29`) прячет кнопки по тексту из `WRITE_LABEL_KEYS` (`board_readonly.js:5-12`) — новую кнопку «run mission» нужно добавить в этот список, иначе она останется видимой.

## Исследование: подтверждение и защита

- Подтверждение перед сохранением: `onSave(box)` — `board_mission_save.js:341` (`grep -n "async function onSave" board_mission_save.js` → `341:  async function onSave(box) {`). Diff считается `currentDiff(box)` (`:175`) через `BoardLogic.diffConfig` (локальный fallback `:178-187`), показывается `diffHtml(diff, labels)` (`:192`: на каждое изменение — строка `<div class="savediff-row"><b>метка</b>: старое → новое</div>`, `:203-205`), панель создаёт `ensurePanel(box)` (`:276`). Само подтверждение — `if (!window.confirm(t("save.confirm")))` (`:358`), после — `doSave(box)` (`:368`).
- Как вызывающий код добавляет дополнительное действие в подтверждение: существующие побочные пути оформлены как save-plan, который возвращает `{ diff, requests }` — `featuresSavePlan(state, missionId, current)` (`:227-244`), `thinkingSavePlan(state, current)` (`:249-259`), `retrievalSavePlan(state, current)` (`:261-271`); вызовы в `board_edit_win.js:533`, `:567`, `:601`, `overridesSavePlan:637`, `engineSavePlan:911`. Новая action добавляется тем же способом: элемент `{field, old, new}` в `diff` (его строки попадают в ту же панель подтверждения) и request в `requests` с `headers: { "X-AHAWR-Dashboard": "1" }` и `expected_version` (`:240-242`). Общий POST — `postJson(url, body, method = "POST", headers = {})` (`:636`), он сам ставит `"X-AHAWR-Dashboard": "1"` (`:642`) и превращает 409 в «план изменился» (`:648-652`).
- Версия настроек в теле: `expected_version` из прочитанного состояния — `data.mission.updated_at` / `data.version` (`:399`, `:403`), для планов — `state.features_version`, `state.thinking_version`, `state.retrieval_version` (`:229-232`, `:257`, `:269`); сервер использует оптимистичный замок (409 при несовпадении).
- Заголовок проверяет middleware `board_header_guard` — `dashboard.py:245-255` (`grep -n "board_header_guard" dashboard.py` → `245:    async def board_header_guard(`, `250: path.startswith(("/api/board/", "/api/host-actions/"))`, `252: ... request.headers.get("x-ahawr-dashboard") != "1"`, `254: return JSONResponse({"error": "missing X-AHAWR-Dashboard header"}, status_code=403)`), подключён строкой `app.middleware("http")(board_header_guard)` (`:257`). Методы GET остаются открытыми.
- Точечная проверка в маршрутах board: `_require_dashboard_header(request)` — `board_api.py:223` (`raise GuardError("missing X-AHAWR-Dashboard header")`, `:225`), вызывается в 16 mutation-маршрутах; отдельно — `cancel_run` (`dashboard.py:582-584`).
- Read-only порт: `cancel_run` — `if request_is_readonly(auth_settings, request): ... status_code=403` (`dashboard.py:585-586`); общий фильтр — `AuthGuard.dispatch` (`dashboard_auth.py:149-152`: write-методы (`_WRITE_METHODS = {"POST","PUT","PATCH","DELETE"}`, `:69`) на LAN-порту при `DASHBOARD_READONLY` → 403 `dashboard is in read-only mode`), флаг — `request_is_readonly = settings.readonly and request_on_lan_port(...)` (`dashboard_auth.py:84-86`, `:72-81`). Литерала `8702` в `dashboard.py` нет (`grep -n "8702" dashboard.py` → 0 совпадений): порт задаётся `DASHBOARD_LAN_PORT` (в `docs/dashboard-lan-access.md:17,19` рекомендуется 8702).
- Новый маршрут под `/api/board/` защищён автоматически: монтаж — `board_api.add_board_routes(app, settings)` (`dashboard.py:261`), роутер с префиксом `APIRouter(prefix="/api/board", tags=["board"])` (`board_api.py:1399`); middleware смотрит на префикс пути и метод, поэтому POST/PUT/DELETE нового маршрута получит 403 без заголовка и 403 read-only на LAN-порту. JS-запрос нового mutation-действия обязан нести заголовок — это проверяет статический тест.
- Тесты правила заголовка: `ahawr-runner/tests/test_dashboard_security.py` — `test_dashboard_header_is_required_on_every_mutating_route` (`:233`) и `test_board_save_without_dashboard_header_is_refused_with_403` (`:401`, `assert refused.json() == {"error": "missing X-AHAWR-Dashboard header"}`); плюс `tests/test_board_js_static.py:182` (`test_every_board_mutation_fetch_carries_the_dashboard_header`) и `tests/test_dashboard_qa_fixture.py:65` (`test_queue_move_without_header_is_refused`).
- Исходные файлы не менялись: только чтение источников и добавление этого раздела в `reports/ahawr-board-run-mission-report-ru.md`.

## Базовые значения проверок

- Среда (правило 8): `python3 -m venv /tmp/venv` + `/tmp/venv/bin/pip install -e '.[dev]'` — успешно (`exit=0`): ruff 0.17.5, mypy 2.4.1, pytest 9.2.0; Python 3.12.16, node v22.23.5.
- `ruff check src/ahawr_runner/board_api.py` → «Found 29 errors.»
- `ruff check src/ahawr_runner/dashboard.py` → «All checks passed!»
- `ruff check src/ahawr_runner/features_config.py` → «All checks passed!»
- `mypy src/ahawr_runner/board_api.py` → «Found 16 errors in 1 file (checked 1 source file)»
- `mypy src/ahawr_runner/dashboard.py` → «Success: no issues found in 1 source file»
- `mypy src/ahawr_runner/features_config.py` → «Success: no issues found in 1 source file»
- Файл дефолтов флагов `features_defaults.json` — JSON, не Python: ruff разбирает его как Python → «Found 9 errors» (первый: B018, строка 1); mypy тоже не применим → «Found 8 errors in 1 file» (например, `Name "false" is not defined`).
- `python -m pytest tests/test_board_i18n.py -q --no-cov` — не запускается: «ERROR: file or directory not found: tests/test_board_i18n.py»; файла нет, i18n-тесты на node: `tests/board_i18n.test.js`, `tests/board_i18n_ui.test.js`.
- `node --test tests/board_mission_save.test.js` → «# tests 1», «# pass 1», «# fail 0», «# duration_ms 155.551794».
- Базовые числа сняты до изменений; исходные и тестовые файлы не трогались (SCOPE — только этот отчёт).

## Реализация T008: `board_run_mission.py`

- Новый модуль `ahawr-runner/src/ahawr_runner/board_run_mission.py` (124 строки, `wc -l`). Коды отказов — именованные константы `REASON_DISABLED = "disabled"`, `REASON_FAILED = "failed_without_retry"`, `REASON_RUNNING = "running"`, `REASON_COMPLETED = "completed"` и `BLOCKED_REASONS: frozenset[str]` (`board_run_mission.py:36-42`); позиция «run next» — `RUN_NEXT_POSITION = 0` (`:45`).
- `mission_run_eligibility(store, mission_id) -> str | None` (`board_run_mission.py:65`): читает только сохранённые строки — `Mission.enabled` (`board.py:76`) и `QueueEntry.enabled` (`board.py:176`), `retry_failed` через существующий helper `_waits_for_retry` (`board.py:113`), running-маркер `status == "active"` с `is_stale_active` (`board.py:117`) и `never_ran` (`board.py:132`), `LiveState.status` `completed`/`failed`/`stopped`. Текст `review_reason` не парится (правило CLAUDE.md про статусы из данных).
- shortcut: когда `status` Live State не записан, берётся вердикт колонки событий `review_status` через `_latest_review_status` (`board.py:545`) текущего задания; апгрейд нужен, когда каждый финал пишет статус (`board_run_mission.py:93-103`).
- `run_next(store, mission_id, expected_version=None) -> list[QueueEntry]` (`board_run_mission.py:107`): при отказе поднимает `GuardError` (тот же канал, что и 409 в board API, `board.py:60`), иначе — `store.move_queue(mission_id, RUN_NEXT_POSITION, expected_version)`. Своего SQL и своей арифметики позиций в модуле нет; перенумерацию делает store (`board_pg.py:1088`, `board.py:1074`).
- Новый тест `ahawr-runner/tests/test_board_run_mission.py` (142 строки, 11 кейсов) на `InMemoryBoardStore`: disabled (строка миссии и строка очереди), running, completed, failed/stopped без флага и с `retry_failed`, отсутствие строки Live State, stale-active (прерванная — очередь её возобновляет), fallback по `review_status` (`pass` → completed, `needs_changes` без retry → failed, с retry → разрешено), `KeyError` для миссии без строки очереди, порядок позиций после перемещения (`["m3","m1","m2"]`, `[0,1,2]`).
- Проверки, выполненные из `ahawr-runner/`:
  - `python -m ruff check src/ahawr_runner/board_run_mission.py tests/test_board_run_mission.py` → «All checks passed!»
  - `python -m mypy src/ahawr_runner/board_run_mission.py` → «Found 34 errors in 2 files (checked 1 source file)»: в `board_run_mission.py` совпадений 0 (`grep -c "board_run_mission.py" в выводе mypy → 0`); 34 — существующие ошибки `board.py`/`board_pg.py`, файлы не менялись.
  - `python -m pytest tests/test_board_run_mission.py --no-cov` → «11 passed, 1 warning in 1.44s» (warning — деписация Starlette/httpx, не наша).
  - `grep -n -i 'select\|update\|insert' src/ahawr_runner/board_run_mission.py` → exit 1, совпадений нет.
  - `git diff --check` → exit 0 (только предупреждения о CRLF в чужих файлах).
- Не запускалось: `node --test` (JS в T008 не тронут), полный pytest-сьют (нужен только новый файл — остальные board-тесты не затронуты).
- Связка с UI не делалась (вне SCOPE): существующий «first»-путь карточки — `POST /api/board/queue/first` (`board_api.py:1874`, `store.move_queue(mission_id, 0, expected)` на `:1880`, `:1885`) — про `mission_run_eligibility` пока не знает; подключать его должен следующий task с флагом.
- Риски и остаток: роута и фронтенда для «run next» нет — флаг в `features_defaults.json` и `X-AHAWR-Dashboard`-путь добавляются в следующей задаче, поэтому сейчас поведение доски байт-в-байт не меняется; `expected_version` по умолчанию `None` (версию должен передавать вызывающий слой); `PgBoardStore.move_queue` (`board_pg.py:1069`) сам running не сторожит — guard в этом пути только в `mission_run_eligibility`, в отличие от `InMemoryBoardStore.move_queue` (`board.py:1065`, guard `_guard_running` — `board.py:1072`).

## Реализация T009: «run now» в `board_run_mission.py`

- Модуль `ahawr-runner/src/ahawr_runner/board_run_mission.py` (217 строк, `wc -l`) дополнен: константы `RESUME_ACTION = "resume"`, `BOUNDARY_STOP_ACTION = "pause_at_boundary"` (`board_run_mission.py:67-68`) и коды ответа `STATUS_RESUME_QUEUED = "resume_queued"`, `STATUS_AFTER_RUNNING = "after_running"` (`:73-74`), оба вынесены в `__all__` (`:37-51`).
- Источник факта «миссия запущена» — тот же, что в разделе «Исследование: действия ops»: `_queue_is_running(ops_store)` (`board_run_mission.py:155-164`) берёт newest `host_snapshot` (`ops_store.get_snapshot("host_snapshot", limit=1)`, `board_ops_store.py:180`) и читает `queue.alive` из `board_ops_state.process_panel` (`board_ops_state.py:144-149`) — как это делает UI (`board_control_view.js:55`).
- `run_now(store, mission_id, ops_store, expected_version=None, executor=None)` (`board_run_mission.py:182`): сначала `run_next(...)` (`:201`), его `GuardError`/`KeyError` не перехватываются; дальше если очередь жива — возврат `{"status": STATUS_AFTER_RUNNING, "mission_id": ..., "offer_action": BOUNDARY_STOP_ACTION}` (`:203-207`), `resume` и `stop_mission`/`pause_at_boundary` не вызываются, предлагается id существующего действия остановки на границе задания (`board_ops_actions.py:116`); иначе — ровно один вызов `resume` (`:209-210`), через `executor` (для тестов) или `_enqueue_action`.
- `_enqueue_action(ops_store, action, args)` (`board_run_mission.py:167-179`) идёт по тому же пути, что prepare/confirm UI: `board_ops_actions.validate_action` (`board_ops_actions.py:288`) → `check_can_enqueue` (`board_ops_guard.py:153`) → `ops_store.insert_command(action, args, "run now")` (`board_ops_store.py:242`) — те же три шага, что `board_ops_api.py:409-410`. Строку исполняет хост-агент (`board_agent.py:596` `resume()`); docker, powershell и shell в модуле нет: `grep -n -i "subprocess\|docker\|powershell\|shell" board_run_mission.py` даёт только два совпадения в docstring (`:15`, `:196`), ни одного вызова.
- **Оговорка про «существующий runner»:** в `board_ops_actions.py` функции-исполнителя нет — файл содержит только каталог `ACTIONS` и `validate_action` (`board_ops_actions.py:288`); enqueue-механизм живёт в `board_ops_api.py:409-410`/`board_ops_store.py:242`. Поэтому `board_ops_actions.py` не менялся; импорт нового модуля в нём отсутствует (`grep -rn "board_run_mission" board_ops_actions.py board_ops_guard.py board_ops_state.py board_ops_store.py` → exit 1, 0 совпадений), то есть цикла нет.
- Тесты: `ahawr-runner/tests/test_board_run_mission.py` (227 строк, 16 кейсов, из них 5 новых для `run_now`) на `InMemoryOpsStore` с сидом снимка `{"queue": {"alive": ...}}` (тот же приём, что `tests/test_board_ops_api.py:524`). Кейсы: idle — ровно одна строка `resume` (`len(ops.list_commands(action=RESUME_ACTION)) == 1`) и порядок очереди `["m1","m2"]`; injected-executor — ровно один вызов `[(RESUME_ACTION, {})]` и никаких строк в сторе; running — точный словарь `{status: after_running, mission_id: "m1", offer_action: pause_at_boundary}`, пустой executor и пустой store, при этом миссия всё равно встала первой (`test_run_now_running_still_moves_the_mission_first`); отказ по guard до касания очереди — `ops.list_commands() == []`.
- Проверки, выполненные из `ahawr-runner/`:
  - `python -m pytest tests/test_board_run_mission.py --no-cov` → «16 passed, 1 warning in 1.25s» (warning — деписация Starlette/httpx, не наша).
  - `python -m ruff check src/ahawr_runner/board_run_mission.py tests/test_board_run_mission.py` → «All checks passed!» (первый запуск flagged UP035 для `typing.Callable`; исправлено на `collections.abc.Callable`).
  - `python -m mypy src/ahawr_runner/board_run_mission.py` → «Found 36 errors in 4 files (checked 1 source file)», совпадений по файлу 0 (`grep -c "board_run_mission.py" → 0`); 36 — существующие ошибки `board.py`/`board_pg.py` плюс подтянутые зависимости `board_ops_settings.py:249`, `board_ops_guard.py:170`; файлы не менялись (база T008 была 34 в 2 файлах).
  - `MYPYPATH=src python -m mypy tests/test_board_run_mission.py` → те же 36 в зависимостях, 0 в тестовом файле.
  - `grep -n "RESUME_ACTION" src/ahawr_runner/board_run_mission.py` → `67:RESUME_ACTION = "resume"`, `209:        executor(RESUME_ACTION, {}) if executor is not None`, `210:        else _enqueue_action(ops_store, RESUME_ACTION, {})`.
  - `git diff --check` → exit 0 (только CRLF-предупреждения в чужих файлах).
- Не запускалось: `node --test` (JS в T009 не тронут), полный pytest-сьют (тронут только новый тестовый файл), `docker`/`powershell` (запрещено правиломи, и в коде их нет).
- Риски и остаток: флага и роута для «run now» нет — функция пока не вызывается из API (`grep -rn "run_now" src/ahawr_runner/` даёт только определение и тесты), поэтому поведение доски не меняется; `_queue_is_running` читает только последний снимок — если агент давно не публиковал снимок, функция считает очередь неживой (апгрейд — проверять возраст снимка, когда добавится роут); `offer_action` — это id действия из каталога, а не уже созданная команда: строку `pause_at_boundary` создаёт оператор через prepare/confirm, если захочет остановить текущую миссию.

## Итоговые проверки

Запуск T022 из `ahawr-runner/`, код не менялся. Среда базовых значений `/tmp/venv` (ruff 0.17.5, mypy 2.4.1) пересоздана тем же способом (`python3 -m venv /tmp/venv` + `pip install -e '.[dev]'`), потому что прежней не было; ruff/mypy ниже запущены в ней.

- `pytest tests/test_board_run_mission.py -q --no-cov -k flag_off` → «1 passed, 30 deselected in 1.96s»
- то же `-k run_next` → «12 passed, 19 deselected in 6.73s»
- то же `-k run_now` → «10 passed, 21 deselected in 5.06s»
- весь файл (для справки) → «31 passed in 10.71s»
- `pytest tests/test_board_i18n.py -q --no-cov` → «ERROR: file or directory not found: tests/test_board_i18n.py» (файла нет, как и в базе; i18n-тесты на node). Не запущен.
- `node --test tests/board_run_mission.test.js` → «# tests 21», «# pass 21», «# fail 0»
- `node --test tests/board_i18n.test.js` (существующая проверка паритета i18n) → «# pass 1», «# fail 0»

Файлы миссии: `board_run_mission.py` (tracked, чист), `tests/test_board_run_mission.py` (tracked, чист), `board_api.py`, `dashboard.py`, `features_config.py` (в `git status` не изменены). Из изменённого `.py` миссии есть только `tests/test_features_config.py`.

| Файл | ruff до → после | mypy до → после |
|---|---|---|
| `board_run_mission.py` | 0 → «All checks passed!» (первый ruff в T009) | «Success: no issues found in 1 source file»; `grep -c board_run_mission.py` = 0 |
| `tests/test_board_run_mission.py` | 0 → «All checks passed!» | с `MYPYPATH=src`: 0 в файле |
| `board_api.py` | 29 → «Found 28 errors.» | 16 → «Found 16 errors in 1 file (checked 1 source file)» |
| `dashboard.py` | 0 → «All checks passed!» | 0 → 0 в файле |
| `features_config.py` | 0 → «All checks passed!» | 0 → «Success: no issues found» |

- `board_api.py` не менялся в рабочем дереве; mypy равен базе (16), ruff даже меньше (28 против 29), поэтому новых ошибок от миссии нет и разбор `git blame` не требуется.
- `git diff --check` → exit 0, предупреждений о пробелах нет (только «LF will be replaced by CRLF»).
- Не запущено: `tests/test_board_i18n.py` (нет файла). `ruff`/`mypy` на `tests/test_features_config.py` не гонялись: он не относится к миссии run-mission.
- Вывод: mypy `board_api.py` = 16 (как в базе), ruff не вырос, `board_run_mission.py` чист, git diff --check чист — ни одна проверка не упала по вине миссии, переделывать задачи не нужно.
