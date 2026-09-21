# results/

Локальные прогоны (`results/local-*`, `results/smoke-*`) игнорируются Git.
Опубликованные данные лежат в `results/published-<date>/`: manifest,
operations/attempts CSV, summary, validation, checksums и `derived/` — в Git как
есть; журналы событий (`*-events.jsonl`, ~24 МБ) — в `events.tar.gz` рядом.
Распаковать перед проверкой:

```bash
tar -xzf results/published-2026-09-21/events.tar.gz -C results
```

Проверить целостность и пересчитать summary:

```bash
uv run python -m tools.validate_results results/published-2026-09-21
```

Перестроить графики и таблицы из raw:

```bash
uv run python -m tools.plot_results results/published-2026-09-21
uv run python -m tools.build_tables results/published-2026-09-21
```

Повторить измерения (новый run ID, старый не перезаписывается):

```bash
make benchmark RUN=local-01
```

Числа будут другими, постановка и закономерность — теми же; `manifest.json`
нового прогона должен совпадать с опубликованным по SHA конфигураций и
`uv.lock`. Формат файлов — в `docs/data-schema.md`.

## Как получен `published-2026-09-21`

Все десять сценариев измерены с чистым рабочим деревом; коммит записан в каждом `manifest.json` (`code.git_commit`, `git_dirty=false`).
Этот прогон заменяет `published-2026-09-20`: у старого прогона в производной
колонке `backoff_ms` для 180 операций C/D сценария `slow_headers` терялась пауза,
прерванная собственным deadline (журналы событий были полными, ошибка была в
выводе строки). Сырые файлы старого прогона не редактировались; они доступны в
истории Git под тегом `run-2026-09-20`.

Отличия кода между прогонами не касаются измеряемой логики границ: добавлено
событие `backoff_interrupted`, ужесточена валидация (полнота прогона, наличие
очереди в событиях), исправлена обработка Ctrl+C, добавлен gate для графиков, а
флаг `git_dirty` в манифесте больше не считает каталог `results/` изменением кода.
