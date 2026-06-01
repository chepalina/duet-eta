# DUET ETA — черновик спецификации

> **Статус:** Черновик. Согласованы: контекст, API-контракт (секция 1 дизайна), архитектура (секция 2 дизайна), черновой набор фичей, модели и обучение (секция 3 дизайна, §7). Осталось: секции 4–6 (см. §8). Финальная спека будет записана в `docs/superpowers/specs/` после прохождения всех секций и согласования.

**Дата:** 2026-05-13
**Автор:** EM Data Platform

---

## 1. Контекст

**DUET ETA** — сопутствующий сервис к продукту **«Доставка данных»** (перенос данных между кластерами).

**Назначение:** Прогнозирование времени доставки данных по имени объекта с учётом текущего состояния системы (нагрузка, сбои, инциденты).

**Потребитель v1:** Внутреннее использование, API-only. Без UI, без алертинга на старте.

---

## 2. Зафиксированные архитектурные решения

### 2.1 Контракт входа

| Параметр | Обязательность | Поведение |
|---|---|---|
| `table_name` | required | Идентификатор таблицы. Уникален в системе Доставки данных. |
| `endpoint_id` | optional | Если задан — фильтрация по конкретному эндпоинту. Если нет — возврат прогнозов по всем активным задачам переноса этой таблицы. |

### 2.2 Обогащение фичей

Клиент передаёт только `table_name [+ endpoint_id]`. Все остальные параметры (`task_type`, `sub_type`, `priority`, `dump_size`, `endpoint_id`, и т.д.) **резолвятся duet-eta самостоятельно** через вызов API «Доставка данных».

### 2.3 Сценарии запроса

Поддерживаются:
- **Задача в очереди** (`status in {new, ready}`) — основной сценарий. `ETA = T_wait + T_exec`.
- **Задача выполняется** (`status = running`) — `ETA = remaining_time` с поправкой на фактический прогресс.
- **Цепочки задач** (`super_task_id`) — агрегация ETA по звеньям через `task_x_task`.

НЕ поддерживается на v1:
- What-if запросы (нет активной задачи в Duet API (сервис «Доставка данных»)) — возвращаем `not_found`, не предсказываем.

### 2.4 Динамика прогноза

ETA реагирует на текущее состояние системы:
- Сбой эндпоинта (`endpoints.status != ok`) → бьёт в `T_exec`
- Забитая очередь / снижение `workers_limit` → бьёт в `T_wait`
- Доля ошибок последних N минут — runtime-сигнал деградации

---

## 3. Подход к модели — Единая модель (v1) с расширяемой архитектурой

Выбран подход A из трёх рассмотренных. Декомпозиция T_wait/T_exec и queueing-модель рассмотрены как возможные эволюции, заложены в архитектуру.

### 3.1 Базовая модель v1

```
[static features + runtime features] → ML → T_total
```

Одна end-to-end модель предсказывает полное время доставки. Runtime-сигналы (сбои, нагрузка, скользящие средние) — обычные фичи на входе.

**Целевая переменная:**
- `T_total` = `status_changed_dttm` (при `status=done`) `− created_dttm` — полное время от создания задачи до завершения.
- Точный источник — `task_status_history`: `changed_dttm` финального статуса `done` `− created_dttm` (на случай нескольких смен статуса в модели `task`).

**Обоснование выбора:**
- Простой пайплайн, быстрый запуск MVP
- Одна модель — одна точка обучения, дебага, мониторинга
- Базовая линия для сравнения будущих версий
- Каузальная зависимость `T_exec ↔ T_wait` (рост `T_exec` тянет вверх очередь, см. п. 3.3) учитывается неявно через общие фичи и сам таргет

### 3.2 Заложенная расширяемость на v2+

Архитектура должна позволять заменить модель без изменения API и переподнятия истории. Реализуется так:

**a) Изоляция модели за интерфейсом**

```python
class ETAPredictor(Protocol):
    def predict(self, features: FeatureVector) -> Prediction: ...

class SingleModelPredictor(ETAPredictor): ...    # v1
class CascadeModelPredictor(ETAPredictor): ...   # v2 (опционально)
```

Сервис работает с протоколом — реализация подменяется без изменения вышестоящего кода и API-контракта.

**b) Универсальный feature store**

Все фичи считаются один раз и складываются в общее хранилище. Любая модель (single, cascade, queueing) использует одни и те же фичи. При переходе на v2 фиче-инжиниринг не переписываем.

**c) Полное логирование инференса**

На каждый запрос сохраняем: `{features, prediction, actual_T_wait, actual_T_exec, actual_total}` после факта завершения задачи. Это даёт датасет для будущего обучения декомпозированных моделей без подъёма истории и базу для A/B сравнения версий.

**d) Breakdown в API — эвристический в v1, честный в v2+**

`eta_breakdown.wait` и `eta_breakdown.exec` в v1 рассчитываются эвристически: `eta_total` делится пропорционально исторической доле `wait/exec` для этого эндпоинта (берётся из тех же агрегатных фичей). Контракт API не меняется при переходе на v2 — breakdown просто становится точнее.

**e) Версионирование модели — отложено до v2**

В MVP не версионируем модели: в S3 один файл `model.lgb`, откат — ручная замена на предыдущий артефакт. В audit log пишем `model_loaded_at` (timestamp загрузки модели сервисом) — минимальная идентификация без оверхеда. Когда потребуется A/B сравнение или формальный rollback — добавим `model_version` опциональным полем API; контракт расширяемый, ломать не придётся.

### 3.3 Замечание про связь T_wait и T_exec

При сбое эндпоинта `T_exec` растёт → задачи дольше висят в `running` → очередь растёт → `T_wait` растёт. Это endogeneity. В v1 (единая модель) она учитывается неявно через общие runtime-фичи и сам таргет. В v2 (если поделим на две модели) — будет учтена явно через каскадную связь либо через queueing-модель для `T_wait`.

### 3.4 Сценарий `running` (поверх ML)

```
elapsed = now() - created_dttm          # predicted_total отсчитывается от created_dttm
predicted_total = model.predict(features)
remaining_eta = max(predicted_total − elapsed, min_floor)
```

### 3.5 Сценарий `super_task` (поверх ML)

Агрегатор поверх per-task прогнозов:
- Последовательные звенья → `sum(eta_i)`
- Параллельные звенья → `max(eta_i)` на уровне
- Тип связи берётся из `task_x_task.link_type`

---

## 4. Фичи (из attributes.md)

Все фичи подаются на вход единой модели. Группировка ниже — концептуальная (для обсуждения и для будущего разнесения по моделям, если перейдём на v2).

### 4.1 Объём и характеристики доставки

Из истории по таблице:
- `dump_size`, `dump_rows` (ключевой)
- `task_type` (backup/restore), `task_sub_type` (full/diff/partition/exchange/gather)
- `endpoint.segments`, `endpoint.workers`, `endpoint.endpoint_type`, `endpoint.version`
- `dump_type` (full/diff), `partitioned_flg`

### 4.2 Очередь и приоритизация

- `priority`, `queue.weight`
- `queue.workers_limit`, `queue.workers_extra`

### 4.3 Временные фичи

Из `created_dttm`: `hour_of_day`, `day_of_week`, `is_weekend`, `is_business_hours`.

### 4.4 Агрегаты по объекту

- `avg_duration_by_table` (median, p90)
- `avg_duration_by_endpoint`
- `avg_duration_by_queue`
- `task_count_by_endpoint` (за последние N дней)
- `historic_wait_share_by_endpoint`, `historic_exec_share_by_endpoint` — нужны для эвристического breakdown в API

### 4.5 Runtime-фичи (динамика, реакция на сбои)

- `endpoint.status` (`ok`/`fail`/`pause`/`decline`) — критично
- `queue.activity_flg`
- `count(task where status in {new, ready, running}) by queue_id` — текущая длина очереди
- Скользящая средняя длительности выполнения по эндпоинту за последние N часов — текущая скорость
- Доля ошибок (`error_message` not null) за последние N минут — прокси деградации

При сбое все runtime-фичи смещаются согласованно (статус → fail, error rate ↑, recent_avg_duration ↑, queue_depth ↑) — модель видит это как «новый режим работы системы» и увеличивает прогноз.

### 4.6 Не используем на v1

- `task.properties` (string без парсинга)
- `txid`, `artefacts`
- Свободный текст `error_message` / `error_reason` (только агрегаты)

---

## 5. API контракт (секция 1 дизайна — согласована)

### 5.1 Endpoint

`POST /v1/eta`

### 5.2 Request

```json
{
  "table_name": "schema.users",
  "endpoint_id": 42
}
```

### 5.3 Response

```json
{
  "table_name": "schema.users",
  "as_of": "2026-05-13T14:32:01Z",
  "predictions": [
    {
      "task_id": 12345,
      "super_task_id": 12300,
      "endpoint_id": 42,
      "status": "running",
      "eta_seconds": 1820,
      "eta_breakdown": {"wait": 0, "exec_remaining": 1820},
      "confidence": {"p50": 1820, "p90": 2450},
      "factors": {
        "endpoint_health": "ok",
        "queue_depth": 7,
        "runtime_adjustment_applied": false
      }
    }
  ],
  "not_found": []
}
```

### 5.4 Контракт ответа

- `predictions` — всегда массив (даже при единичном результате)
- `eta_breakdown` — клиент видит, где время: ожидание vs выполнение
- `confidence: {p50, p90}` — квантильный прогноз
- `factors` — объяснение, почему ETA такой; критично при срабатывании runtime-коррекций
- `not_found` — перечисление таблиц/эндпоинтов без активных задач
- `eta_breakdown.wait` / `eta_breakdown.exec` в v1 рассчитываются эвристически из исторической доли; в v2+ — точно, контракт не меняется
- В MVP версия модели в ответе не возвращается. Когда потребуется — добавим опциональное поле `model_version` без breaking change.

### 5.5 Коды ответа

| Код | Когда |
|---|---|
| `200` | Успех (включая пустой `predictions` + заполненный `not_found`) |
| `404` | Таблица не существует в Delivery |
| `503` | Duet API недоступен. Не возвращаем «придуманный» прогноз. |

---

## 6. Архитектура (секция 2 дизайна — согласована)

### 6.1 Нефункциональный контекст

- **Нагрузка:** единичные RPS (внутренний инструмент). Архитектура спроектирована под этот режим — без Redis, Kafka, стрим-консьюмеров.
- **Целевая латентность:** p50 ~200ms, p99 ~500ms — с большим запасом, оптимизировать не требуется.

### 6.2 Высокоуровневая схема

```
        Клиент ─POST /v1/eta─▶  DUET ETA Service (FastAPI, single instance)
                                      │
                                      ├─▶ Duet API (резолв таблицы → активные задачи)
                                      │
                                      ├─▶ Feature Store (ClickHouse/GP, офлайн-агрегаты)
                                      │
                                      ├─▶ Predictor (LightGBM из S3)
                                      │
                                      └─▶ Audit Log (ClickHouse, синхронный INSERT)

        Offline:
            Airflow ─ batch_features  ─▶ Feature Store
                    └ train_model     ─▶ S3 (model.lgb + manifest.json)
```

### 6.3 Компоненты

| Компонент | Назначение | Стек |
|---|---|---|
| HTTP API | Принимает запросы, валидирует, формирует ответ | FastAPI + Pydantic |
| Resolver | Дёргает Duet API по `table_name [+ endpoint_id]`, получает активные задачи с контекстом | httpx |
| Feature Builder | Собирает FeatureVector из payload Duet API + офлайн-агрегатов Feature Store | Python |
| In-process cache | TTL 30s LRU, снимает дубли при пиках | `cachetools.TTLCache` |
| Predictor | `ETAPredictor` интерфейс. v1: SingleModelPredictor (LightGBM L2 на log-таргете, p90 через эмпирические интервалы) | LightGBM |
| Audit Log writer | Синхронный INSERT в ClickHouse: `{ts, request, features, prediction, model_loaded_at, task_id}` | clickhouse-driver |
| Feature Store | Офлайн-агрегаты по таблицам/эндпоинтам/очередям + скользящие средние, обновление батчами | ClickHouse или Greenplum |
| Audit Log table | Append-only история инференсов, позже джойнится с фактом завершения для обучения и анализа | ClickHouse |
| Airflow DAGs | `batch_features` (раз в N часов) и `train_model` (раз в неделю) | Airflow |
| Model artifact | Один файл `model.lgb` в S3. Без версионирования и manifest в MVP. | S3 |

### 6.4 Что НЕ берём в MVP (специально под низкие RPS и быстрый старт)

- Redis cache → in-process dict с TTL
- Kafka producer для аудита → синхронный INSERT в ClickHouse
- Stream Updater через Kafka → runtime-фичи приходят в payload Duet API или считаются батчем
- Runtime State Store как отдельный компонент → не нужен
- Async параллелизм по задачам → последовательная обработка
- MLflow Model Registry → один файл `model.lgb` в S3
- Версионирование моделей → один артефакт, откат через ручную замену файла. В audit log пишем `model_loaded_at` для базовой идентификации.
- Канареечный деплой моделей → прямая замена файла в S3 и перезапуск сервиса

### 6.5 Поток обработки запроса

1. HTTP API принимает `POST /v1/eta`
2. In-process cache по `(table_name, endpoint_id)` — хит ⇒ ответ
3. Resolver → Duet API `GET /tasks?table=...&active=true`
4. Если задач нет → ответ с `not_found`
5. Для каждой задачи последовательно:
   - Feature Builder: payload + чтение агрегатов из Feature Store
   - Predictor.predict() → `{T_total, p50, p90}`
   - Поправка для `running` через `elapsed`
   - Эвристический breakdown через `historic_wait_share`
6. Агрегация для `super_task`
7. INSERT в Audit Log
8. Ответ клиенту

### 6.6 Runtime-фичи (упрощение под низкие RPS)

- **Острые сигналы** (`endpoint.status`, длина очереди, приоритеты) — приходят прямо в payload Duet API на каждый запрос.
- **Скользящие средние** (`recent_avg_duration_60m`, `error_rate_5m`) — считаются батчем раз в 5–15 мин в Airflow и кладутся в Feature Store.
- Свежесть скользящих средних с лагом до 15 мин достаточна. При необходимости батч заменим на стрим без изменения интерфейса Feature Store.

### 6.7 Деплой

- Один контейнер, Uvicorn workers=1
- Health/readiness endpoints проверяют доступность Duet API и Feature Store
- Конфиг через env: `DUET_API_URL`, `FEATURE_STORE_DSN`, `CLICKHOUSE_DSN`, `MODEL_S3_PATH`
- Структурное JSON логирование

### 6.8 Внешние зависимости и деградация

| Зависимость | Если недоступна |
|---|---|
| Duet API | `503` — критическая |
| Feature Store | Глобальные дефолты (медианы по типам задач), точность падает, сервис работает |
| Audit Log | Логируем ошибку, ответ клиенту не блокируется |

---

## 7. Модели и обучение (секция 3 дизайна — согласована)

### 7.1 Таргет

- `y = log1p(T_total)`, где `T_total = status_changed_dttm` (при `status=done`) `− created_dttm` (сек). Лог гасит правый хвост распределения длительностей.
- Train только на `status=done`. Ретраи → берётся финальная успешная попытка. fail/cancel исключены из обучения.
- На инференсе `expm1(pred)` возвращает время в секундах.

### 7.2 Алгоритм и квантили

- Одна модель `LightGBM`, `objective=l2` на log-таргете. Для логнормальных длительностей минимум L2 в лог-пространстве даёт оценку, близкую к медиане, поэтому `eta_seconds` = `expm1(pred)` = `p50` бесплатно.
- `p90 = eta_seconds × k`, где `k` — эмпирический 90-й перцентиль отношения `actual/pred`, посчитанный по страте `endpoint_id → endpoint_type → global` (иерархический fallback). `k ≥ 1` по построению → quantile crossing невозможен.
- Категориальные фичи (`task_type`, `task_sub_type`, `endpoint_type`, ...) — через native categorical LightGBM, без ручного энкодинга.
- `eta_breakdown.wait/exec` остаётся эвристикой через `historic_wait_share` (§3.2d) — модель единая, breakdown не требует отдельной модели.

### 7.3 Point-in-time correctness (обязательно)

- Каждая фича обучающей строки берётся **на момент `created_dttm`** этой задачи.
- Агрегаты (`avg_duration_by_*`, скользящие средние) считаются только по задачам, завершённым **строго до** `created_dttm` → нет утечки будущего.
- Runtime-снимок (`endpoint.status`, `queue_depth`, `error_rate`) — as-of `created_dttm`.
- Тренировочный датасет строится джойном «задача × состояние-as-of-`created_dttm`».

### 7.4 Валидация

- **Time-based split**: train — старый период, holdout — последние 3–4 недели. Без random shuffle (иначе утечка по времени).
- Метрики: точечная — `MedAPE` + `MAE` (сек); интервал — **coverage p90** (доля `actual ≤ p90`, цель ≈90%) + pinball loss.
- **Baseline для побития**: наивный прогноз = историческая медиана по `(endpoint_id, task_sub_type)`. Модель уходит в прод только если бьёт baseline на holdout.

### 7.5 Cold start

- Отдельной модели нет. Работает иерархический fallback фичей: нет истории по таблице → `by_endpoint + sub_type` → `by_type` → глобальная медиана. Та же иерархия для множителя `k`.
- Совсем новая таблица без истории → опора на статику (`dump_size`, тип задачи) + агрегаты эндпоинта. Опциональный флаг `low_history` в `factors` ответа.

### 7.6 Пайплайн обучения и переобучение

- Airflow DAG `train_model` раз в неделю.
- Полный retrain на скользящем окне **последние 6 месяцев** `done`-истории. Инкрементального/онлайн-обучения в MVP нет.
- Артефакт в S3: `model.lgb` + рядом таблица страт с множителями `k` (p90). Без версионирования (§3.2e); в audit log пишем `model_loaded_at`.

---

## 8. TODO — оставшиеся секции дизайна

- [x] **Секция 1 — API контракт.** Согласована.
- [x] **Секция 2 — Архитектура.** Согласована.
- [x] **Секция 3 — Модели и обучение.** Согласована (см. §7).
- [ ] **Секция 4 — Хранилище и батч-вычисление фичей.** Схема таблиц Feature Store, DAGи Airflow, частота обновления.
- [ ] **Секция 5 — Обработка ошибок, fallback, observability.** Метрики качества прогноза, мониторинг дрифта, алерты.
- [ ] **Секция 6 — MVP scope и план релизов.** Что в v1, что в v2.

---

## 9. Открытые вопросы

- ClickHouse vs Greenplum для Feature Store — финализировать в секции 4 (зависит от того, что уже есть в инфре команды)

_Закрыто в секции 3:_ алгоритм (LightGBM, L2 на log-таргете), квантили (point + эмпирический p90), частота переобучения (раз в неделю, окно 6 мес), cold start (иерархический fallback фичей)._
