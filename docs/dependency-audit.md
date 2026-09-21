# Аудит зависимостей

Что проверено по исходникам установленных версий, а не по пересказу. Версии —
из `uv.lock`; SHA lock-файла записывается в каждый `manifest.json`.

## Версии основного прогона

| Пакет | Версия | Роль |
|---|---|---|
| CPython | 3.14.7 (`.python-version`: 3.14) | runtime |
| aiohttp | 3.14.3 | клиент и сервер |
| pydantic | 2.13.5 | строгая валидация YAML-конфигурации |
| PyYAML | 6.0.3 | SafeLoader с запретом дублей ключей |
| uv | 0.12.17 | установка и lock |
| pytest / pytest-asyncio | 9.1.1 / 1.4.0 | тесты, session-scoped loop |
| matplotlib | 3.11.2 | только `tools/plot_results.py`, не импортируется стендом |

## aiohttp 3.14.3: что важно для измерений

Файлы — в установленном пакете `aiohttp/`; номера строк соответствуют этой версии.

**`ClientTimeout` (`client.py`).** Поля `total`, `connect`, `sock_connect`,
`sock_read`, `ceil_threshold=5`. `connect` включает ожидание свободного соединения
в пуле, `sock_read` — ожидание порции данных. Таймеры с длительностью
≥ `ceil_threshold` (5 с) округляются вверх до целой секунды
(`helpers.py`, `calculate_timeout_when`). Все таймауты стенда короче 5 с,
округление не действует.

**Внутренний повтор (`client.py`, `_request`).** Для идемпотентных методов при
`ClientOSError`/`ServerDisconnectedError` на переиспользованном соединении запрос
отправляется повторно один раз (`retry_persistent_connection`, приватный флаг
`_retry_connection`, по умолчанию `True`). Следствие: один вызов адаптера не
обязан быть одним запросом на сервере. Стенд считает `adapter_attempts` и
`server_arrivals` раздельно и не отключает флаг через приватное поле. В сценариях
P0 сервер не рвёт соединения, поэтому расхождений не ожидается; при их появлении
это будет видно в `attempts.csv`.

**`on_request_end` (`client.py`).** Сигнал отправляется перед `return resp`, то
есть после заголовков и до чтения тела. Поэтому он не используется как конец
операции; стенд пишет свои `headers_received`, `body_read_finished`,
`response_context_exited`.

**`on_response_chunk_received` (`client_reqrep.py`, `read()`).** Отправляется один
раз после `content.read()` всего тела, а не на каждый TCP-пакет. Стенд читает
тело через `iter_chunked(4096)` и не приравнивает свои порции к пакетам.

**Tracing (`tracing.py`).** Используются `on_connection_queued_start/end`,
`on_connection_create_start/end`, `on_connection_reuseconn`,
`on_request_headers_sent`. Контекст запроса передаётся через
`trace_request_ctx`, чтобы связать событие с `operation_id`/`attempt_no`.

**Исключения (`client_exceptions.py`).** `ConnectionTimeoutError` →
`ServerTimeoutError` → `asyncio.TimeoutError`. Адаптер ловит
`ConnectionTimeoutError` как `connect_timeout`, остальные `TimeoutError` как
`attempt_timeout`. Внешний `asyncio.timeout_at` доставляет внутрь адаптера
`CancelledError`, а не `TimeoutError`, и превращает его в `TimeoutError` только
при выходе из своего контекста — так два источника таймаута разделены
структурно.

**Сервер (`web.py`, `web_protocol.py`).** `handler_cancellation` — параметр
`AppRunner`; по умолчанию `False`. `aiohttp.test_utils.TestServer.start_server`
жёстко передаёт `handler_cancellation=True`, поэтому стенд не использует
`TestServer`, а поднимает `AppRunner` + `SockSite` на сокете, привязанном к порту 0.
`shutdown_timeout` задаётся на runner (на site — deprecated).

**`ClientSession`.** Пул соединений принадлежит session; в стенде session живёт
весь независимый повтор. `trust_env=False`, редиректы выключены на уровне вызова.

## asyncio 3.14

- `asyncio.timeout_at(when)` — абсолютное время по `loop.time()`; при истечении
  отменяет текущую task и на выходе превращает свой `CancelledError` в
  `TimeoutError`. `expired()` доступен после выхода. Если task отменена и снаружи,
  и таймером, `uncancel()` не обнуляет счётчик, и наружу выходит
  `CancelledError`; стенд сохраняет `scope_expired` и тип исключения.
- Ожидание `Semaphore.acquire()` отменяемо; после `CancelledError` permit не
  удерживается (проверено тестом `test_d_gives_up_while_waiting_for_the_semaphore`).

## asyncly (P1, не подключён)

Адаптер не реализован. Перед подключением нужно проверить по исходникам выбранной
версии: что охватывает timeout `BaseHttpClient`, что означает число retries,
можно ли штатно оставить одну попытку, кто владеет session, как обрабатывается
отмена. До этого `asyncly` не входит в матрицу.
