# Карта утверждений

Каждый тезис, который выводится из этого стенда, → где доказательство. `kind`: doc (документация/исходник
зависимости), source (наш код), measurement (raw данные прогона), inference
(вывод из измерений), limitation. Статус: draft → verified после сверки с
данными `results/published-2026-09-20`.

| ID | Тезис | kind | Доказательство | Область | Контрпример / не проверено | Статус |
|---|---|---|---|---|---|---|
| C01 | Три попытки по 400 мс с паузами 100 и 200 мс — это 1500 мс, а не «таймаут 400». | measurement | S04, политика B: `p50_all_ms` ≈ 1507; `attempts.csv` показывает три `attempt_timeout` | стенд, N=90 | Если сервер отвечает быстрее `total`, B укладывается в B (S01–S03). | verified |
| C02 | Deadline на retry-цикл (C и D) в S04 останавливает цикл в паузе и не запускает третью попытку. | measurement | S04: C и D `deadline_exceeded`, `adapter_attempts`=2, `server_arrivals`=2 | стенд | — | verified |
| C03 | В S06 C не ограничила ожидание семафора: успех через 1124 мс (p50) при B=1000; D прервала ожидание на 1000 мс без единого HTTP-вызова. | measurement | S06: C `n_success_late`=N, `useful_success_rate`=0; D `n_deadline_exceeded`=N, `adapter_attempts`=0; события `holder_ready` до `operation_started` | стенд; семафор=1 | C по определению начинает новый B после допуска. Без очереди C и D не отличаются (S01). | verified |
| C04 | Очередь пула находится внутри попытки: в S07 C и D одинаково прерывают ожидание на 1000 мс. | measurement | S07: C и D `deadline_exceeded`, `pool_wait_interrupted`=true в `attempts.csv`, `server_arrivals`=0 | стенд; connector=1 | Короткий `connect` ограничивает очередь и без deadline (IT06). | verified |
| C05 | Быстрые заголовки не означают результат: в S05 заголовки приходят за миллисекунды, полный body — через 1146 мс (p50). | measurement | S05: A/B `headers_offset_ms` − `started` < 10, `body_finished_offset_ms` − `started` > 1100; C/D `deadline_exceeded` после `headers_received` | стенд; `total`=1600 включён | `total` попытки сам ограничил бы чтение при 1600 мс (IT05). | verified |
| C06 | После внешней отмены в паузе новая попытка не начинается; после отмены в HTTP тоже. | measurement | S08, S09: `adapter_attempts`=1 у всех, нет `backoff_finished`; валидатор без проблем | стенд | Не доказывает отмену внешних эффектов на сервере. | verified |
| C07 | Клиентская отмена не останавливает серверный handler при `handler_cancellation=false`: он дописывает ответ позже. | measurement | S08: `server_headers_prepared` через ~300 мс после `server_request_started`, при отмене клиента на ~100 мс | стенд; режим сервера явный | При `handler_cancellation=true` поведение другое; не измерялось в full. | verified |
| C08 | При временной 503 retry даёт полезный результат в срок, при постоянной — только лишние запросы. | measurement | S02: B/C/D `useful_success_rate` vs A; S03: `server_arrivals_per_op` 3 vs 1 при нулевом успехе | стенд; script задан | Слишком короткий бюджет мог бы не дать восстановиться. | verified |
| C09 | `ClientTimeout.total` включает ожидание свободного соединения; `connect` тоже. | doc | aiohttp 3.14.3 `client_reference`, `ClientTimeout`; IT06 | версия зафиксирована | — | verified |
| C10 | `on_request_end` срабатывает до чтения тела. | doc | `aiohttp/client.py` 3.14.3: `send_request_end` перед `return resp`; body читается отдельно | версия зафиксирована | — | verified |
| C11 | Внутри адаптера `TimeoutError` — только транспортный; внешний scope доставляет `CancelledError`. | source | `adapters/http/client.py`, `docs/decisions/003`; тест `test_race_between_cancel_and_deadline_keeps_diagnostics` | CPython 3.14 | — | verified |
| C12 | Overshoot D над `t0+B`: медиана 1,3 мс по 360 операциям, максимум 145 мс (одна операция S05), остальные 359 в пределах 6,2 мс. | measurement | operations.csv S04–S07, policy D; `slow_body-r0-D-m0026`: отмена на клиенте и серверный chunk 14 задержались на ~145 мс одновременно, причина по журналам не устанавливается | стенд, loopback, свободный loop | Блокирующий код или загруженный loop увеличили бы overshoot; не измерялось. | verified |
| C13 | Один вызов адаптера не обязан быть одним запросом к серверу. | doc | `aiohttp/client.py`: `retry_persistent_connection` | aiohttp 3.14.3 | В P0 расхождений не ожидается: соединения не рвутся. | verified |
| C14 | Все выводы относятся к loopback, одному loop, closed-loop нагрузке и указанным версиям. | limitation | `docs/limitations.md` | — | — | verified |
