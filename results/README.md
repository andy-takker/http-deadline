# results/

Локальные прогоны (`results/local-*`, `results/smoke-*`) игнорируются Git.
Опубликованные данные статьи лежат в `results/published-<date>/`: manifest,
operations/attempts CSV, summary, validation, checksums и `derived/` — в Git как
есть; журналы событий (`*-events.jsonl`, ~24 МБ) — в `events.tar.gz` рядом.
Распаковать перед проверкой:

```bash
tar -xzf results/published-2026-09-20/events.tar.gz -C results
```

Проверить целостность и пересчитать summary:

```bash
uv run python -m tools.validate_results results/published-2026-09-20
```

Перестроить графики и таблицы из raw:

```bash
uv run python -m tools.plot_results results/published-2026-09-20
uv run python -m tools.build_article_tables results/published-2026-09-20
```

Повторить измерения (новый run ID, старый не перезаписывается):

```bash
make benchmark RUN=local-01
```

Числа будут другими, постановка и закономерность — теми же; `manifest.json`
нового прогона должен совпадать с опубликованным по SHA конфигураций и
`uv.lock`. Формат файлов — в `docs/data-schema.md`.

## Как получен `published-2026-09-20`

Восемь сценариев измерены на коммите `3ce8db3` (commit K). Флаг `git_dirty=true`
в манифестах честный: во время прогона в рабочем дереве лежали незакоммиченные
`docs/*.md`, `README.md`, `LICENSE`, `articles/`, `.pre-commit-config.yaml` и
косметика в `tools/plot_results.py`; ни один из этих файлов не участвует в
измерении.

`cancel_in_http` и `cancel_in_backoff` перезапущены на коммите `e6dd8b3`
(commit K2) после того, как валидатор ошибочно пометил отменённые операции D как
«без enforced deadline»: у отменённой task нет объекта результата, а граница D
известна по определению (t0 + B). Изменение затронуло только вывод строк
(`adapters/results/rows.py`) и тест; `ExecuteOperation`, адаптер, сервер и
конфигурации между K и K2 идентичны (`git diff 3ce8db3 e6dd8b3 --stat`).
Первые прогоны этих двух сценариев на K перезаписаны флагом `--overwrite`; их
таблицы были теми же (все 90 операций на политику `externally_cancelled`,
1 попытка), но файлы не сохранены.
