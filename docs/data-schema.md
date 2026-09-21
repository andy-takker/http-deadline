# Схема данных прогона

```text
results/<run-id>/<scenario>/
├── manifest.json        код, зависимости, окружение, разрешённая конфигурация
├── operations.csv       одна строка на начатую операцию (включая warmup)
├── attempts.csv         одна строка на вызов адаптера
├── client-events.jsonl  события клиента, control-задач и runner
├── server-events.jsonl  события серверных handlers
├── summary.json         производные метрики; пересчитываются из operations.csv
├── validation.json      результат проверки инвариантов при записи
├── checksums.sha256     SHA256 пяти raw-файлов (без самого checksums)
└── derived/             графики и таблицы; raw не меняются
```

`schema_version` = 1 во всех файлах. Единицы — в имени поля (`*_ms`). Все
`*_offset_ms` — от начала прогона сценария (origin `loop.time()`); длительности —
разности. Пустая ячейка CSV = наблюдение отсутствует; 0 никогда не подставляется.
Булевы — `true`/`false`.

## operations.csv

| Поле | Значение |
|---|---|
| `run_id`, `repetition_id`, `scenario_id`, `policy_id`, `operation_id` | идентификация |
| `role` | `measured` / `warmup`; control-запросы не являются операциями |
| `submitted_offset_ms` | runner создал task (лаг планировщика до `started`) |
| `started_offset_ms` | t0: вход в `ExecuteOperation`, до семафора |
| `completed_offset_ms` | t_done: `await` завершился у runner |
| `duration_ms` | `completed − started` |
| `budget_ms` | B |
| `target_deadline_offset_ms` | t0 + B, для всех политик |
| `enforced_deadline_offset_ms` | абсолютная граница `timeout_at`; пусто у A/B |
| `outcome` | terminal outcome, ровно один |
| `last_failure_kind`, `last_http_status` | причина последней попытки |
| `adapter_attempts` | число вызовов адаптера |
| `server_arrivals` | число `server_request_started` с ролью операции (без control) |
| `semaphore_wait_ms` | до `semaphore_acquired` или до прерывания |
| `pool_wait_ms` | сумма очередей пула по попыткам, прерванные включены |
| `backoff_ms` | сумма фактически прошедших пауз; прерванная пауза закрывается событием `backoff_interrupted` (в старых журналах — первым `cancellation_observed`/`scope_expired_observed`) |
| `body_ready_offset_ms` | полный валидный body получен |
| `external_cancel_requested_offset_ms` | runner вызвал `task.cancel()` |
| `scope_expired` | собственный `timeout_at` истёк |
| `payload_ready` | валидный body был получен (даже если outcome не success) |
| `overshoot_ms` | `max(0, duration − budget)` |
| `success_within_budget` | `outcome == success AND duration <= budget` |
| `local_resources_released` | task операции завершена и семафор стенда не заблокирован после неё; это не аудит всех permits и соединений пула |
| `server_observation_complete` | все handlers операции завершились в grace |
| `note` | причина harness-исхода |

## Terminal outcomes

| `outcome` | Значение |
|---|---|
| `success` | полный валидный результат; своевременность — отдельный флаг |
| `deadline_exceeded` | собственная граница истекла (или проверка обнаружила истечение) |
| `attempts_exhausted` | все N попыток закончились retryable-ошибками |
| `upstream_error` | ошибка, не разрешённая к повтору (например, 400) |
| `invalid_response` | тело не прошло проверку маркера/operation_id/лимита |
| `externally_cancelled` | вызывающая сторона отменила task; наблюдение runner |
| `harness_timeout` | сработал watchdog стенда; прогон invalid |
| `harness_error` | сбой сервера/recorder/gate; прогон invalid |

Инвариант: сумма outcomes по ячейке = `n_started`. `success_within_budget` и
`success_late` — разбиение `success`, не отдельные исходы.

## attempts.csv

`operation_id`, `attempt_no`, `started/finished_offset_ms`, `attempt_duration_ms`,
`status`, `failure_kind`, `interrupted` (нет `attempt_finished`),
`timeout_total_ms`, `pool_wait_ms`, `pool_wait_interrupted`, `connection_mode`
(`created`/`reused`), `headers_offset_ms`, `body_finished_offset_ms`,
`response_context_exited_offset_ms`, `bytes_read`, `application_send_events`
(число `request_headers_sent`), `server_arrivals` (для этого `attempt_no`).

## События

```json
{"schema_version": 1, "seq": 17, "source": "client", "event": "attempt_started",
 "run_id": "...", "operation_id": "...", "attempt_no": 1, "offset_ms": 12.345,
 "attributes": {}}
```

Клиент: `operation_started/finished`, `semaphore_wait_started/acquired/
interrupted/released`, `attempt_started/finished/failed/cancelled`,
`pool_wait_started/finished`, `connection_create_started`, `connection_created`,
`connection_reused`, `request_headers_sent`, `headers_received`,
`body_read_finished`, `response_context_exited`, `backoff_started/finished/interrupted`,
`external_cancel_requested`, `cancellation_observed`, `scope_expired_observed`,
`holder_ready`, `holder_release_requested`, `holder_released`,
`control_headers_received`, `control_release_requested`, `control_finished`.

Сервер: `server_request_started` (`arrival`, `role`), `server_headers_prepared`,
`server_body_chunk_written`, `server_body_finished`, `server_handler_cancelled`,
`server_write_failed`, `server_handler_finished`.

`scope_expired_observed` — момент, когда код увидел истёкшую границу, а не момент
запуска таймера.

## summary.json

По каждой ячейке (scenario, policy) и по каждому повтору внутри: `n_started`,
`n_success`, `n_success_within_budget`, `n_success_late`, `n_<outcome>`,
`useful_success_rate` (`null` для cancel-сценариев), `p50/p95/max_all_ms`,
`p50/p95_success_ms`, `adapter_attempts_per_op`, `server_arrivals_per_op`,
`p50/max_overshoot_ms`. Квантили — nearest-rank; пустая выборка → `null`.

## manifest.json

`run_id`, `created_utc`, `profile`, `code` (git commit, dirty, SHA config и lock),
`dependencies`, `environment`, `async_runtime`, `measurement`,
`resolved_config`, `run_status`, `invalid_reasons`, `policy_orders`,
`not_applicable`, `events_recorded`.
