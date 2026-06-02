# DUET ETA — спецификация дизайна

> **Статус:** Дизайн согласован — 6 секций (API §5; архитектура §6; модели и обучение §7; хранилище §8; observability §9; MVP scope §10). Открытые вопросы — §12. Следующий шаг — план реализации.

**Создано:** 2026-05-13 · **Финализировано:** 2026-06-01
**Автор:** EM Data Platform (Data Platform)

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
- **Задача в очереди** (`status in {new, ready}`) — основной сценарий. Полное `T_total = T_wait + T_exec`, остаток считается через §3.4.
- **Задача выполняется** (`status = running`) — остаток через §3.4 с поправкой на прошедшее время.
- **Цепочки задач** (`super_task_id`) — в v1 возвращаем per-task ETA по каждому звену (`super_task_id` в ответе informational). Chain-level агрегат (sum/max) в ответе **не отдаётся** — отложено в v2 (§3.5, §10.4).

НЕ поддерживается на v1:
- What-if запросы (нет активной задачи) — возвращаем `404`, не предсказываем (в v1 «таблицы нет» и «задач нет» не разделяем, §5.5).
- Задачи на эндпоинтах в `fail`/`pause` (статус из таблицы `endpoint_status`, §8.2, **не из Duet API**) — вне скоупа, отдаём в `not_found` (§2.4).

### 2.4 Динамика прогноза

ETA реагирует на текущее состояние системы (среди работающих эндпоинтов):
- Забитая очередь / снижение `workers_limit` → бьёт в `T_wait`
- Эндпоинт работает, но медленнее обычного (рост `recent_avg_duration`, доля ошибок) → бьёт в `T_exec`

Эндпоинты в `fail`/`pause` (полностью неработоспособны) — **вне скоупа**: задачи на них не прогнозируем, отдаём в `not_found` (§5.4). Статус эндпоинта берётся из таблицы `endpoint_status` (§8.2), **не из Duet API**; как фича модели он не используется — реактивность строится на сигналах очереди и мягкой деградации.

---

## 3. Подход к модели — Единая модель (v1) с расширяемой архитектурой

Выбран подход A из трёх рассмотренных. Декомпозиция T_wait/T_exec и queueing-модель рассмотрены как возможные эволюции, заложены в архитектуру.

### 3.1 Базовая модель v1

```
[static features + runtime features] → ML → T_total
```

Одна end-to-end модель предсказывает полное время доставки. Runtime-сигналы (нагрузка очереди, состояние эндпоинта) — обычные фичи на входе.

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

На каждый прогноз сохраняем `{features, prediction}` (§6.9 `audit_log`). Факт (`actual_T_wait/exec/total`) в строку **не** пишется — добирается join'ом `task_id → task_status_history` после завершения задачи. Это даёт датасет для будущего обучения декомпозированных моделей без подъёма истории и базу для A/B сравнения версий.

**d) Breakdown в API — эвристический в v1, честный в v2+**

`eta_breakdown.wait` и `eta_breakdown.exec` в v1 рассчитываются эвристически: `eta_total` делится пропорционально исторической доле `wait/exec` для этого эндпоинта (берётся из тех же агрегатных фичей). Контракт API не меняется при переходе на v2 — breakdown просто становится точнее.

**e) Версионирование модели — отложено до v2**

В MVP не версионируем модели: в Postgres лежат `model_artifact` (бинарь модели, bytea) + таблица `strata_k`, откат — ручная замена пары (флаг `is_active` / перезапись) на предыдущую версию. В audit log пишем `model_loaded_at` (timestamp загрузки модели сервисом) — минимальная идентификация без оверхеда. Когда потребуется A/B сравнение или формальный rollback — добавим `model_version` опциональным полем API; контракт расширяемый, ломать не придётся.

### 3.3 Замечание про связь T_wait и T_exec

При сбое эндпоинта `T_exec` растёт → задачи дольше висят в `running` → очередь растёт → `T_wait` растёт. Это endogeneity. В v1 (единая модель) она учитывается неявно через общие runtime-фичи и сам таргет. В v2 (если поделим на две модели) — будет учтена явно через каскадную связь либо через queueing-модель для `T_wait`.

### 3.4 Расчёт остатка ETA (поверх ML, для всех активных статусов)

Модель всегда предсказывает полное `T_total` от `created_dttm` при текущем состоянии системы. Сервис вычитает прошедшее время — единообразно для `new/ready/running`:

```
elapsed = now() - created_dttm          # predicted_total отсчитывается от created_dttm
predicted_total = model.predict(features)
remaining_eta = max(predicted_total − elapsed, min_floor)
```

- `min_floor` — нижняя отсечка (по умолчанию 30 сек): защищает от нулевого/отрицательного остатка, когда задача идёт дольше прогноза.
- `predicted_total` пересчитывается на каждом запросе по свежему снимку состояния (§7.3) → при сбое остаток растёт, при разгрузке падает.

### 3.5 Сценарий `super_task` (агрегат — v2, в v1 не отдаётся)

В v1 chain-level ETA в ответе **не возвращается** — клиент получает per-task прогнозы по каждому звену. Агрегатор (v2) поверх per-task прогнозов:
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

### 4.5 Runtime-фичи (динамика, реакция на нагрузку и мягкую деградацию)

- `queue.activity_flg`
- `count(task where status in {new, ready, running}) by queue_id` — текущая длина очереди
- Скользящая средняя длительности выполнения по эндпоинту за последние N часов (`recent_avg_duration_60m`) — текущая скорость
- Доля ошибок (`error_message` not null) за последние N минут (`error_rate_10m`) — прокси мягкой деградации

`endpoint.status` как фича **не используется**: эндпоинты в `fail`/`pause` вне скоупа (§2.4), а среди работающих статус не варьируется. Все runtime-фичи выше реконструируемы из `task_status_history` — это критично для point-in-time обучения (§7.3). При мягкой деградации (эндпоинт ещё `ok`, но медленный) `recent_avg_duration` и `error_rate` растут согласованно → модель видит «более медленный режим» и увеличивает прогноз. На обучении эти фичи реконструируются из истории; на serve берутся из таблицы `endpoint_status` (§8.2), наполнение которой real-time-статусом пока открыто (§12).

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
- `not_found[]` — задачи/эндпоинты, **исключённые из прогноза в рамках успешного ответа** (`fail`/`pause`, §2.4). В v1 практически всегда пуст (отсев дремлет, §10.2). Полностью пустой результат — это `404`, не `200` (§5.5).
- `eta_breakdown.wait` / `eta_breakdown.exec` в v1 рассчитываются эвристически из исторической доли; в v2+ — точно, контракт не меняется
- В MVP версия модели в ответе не возвращается. Когда потребуется — добавим опциональное поле `model_version` без breaking change.

### 5.5 Коды ответа

| Код | Когда |
|---|---|
| `200` | Есть ≥1 прогноз (опц. `not_found[]` для частично исключённых; в v1 пуст) |
| `404` | Нет результата: таблица не найдена в Delivery **или** активных задач нет — в v1 не разделяем |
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
                                      ├─▶ Duet API (резолв таблицы → активные задачи + контекст)
                                      │
                                      ├─▶ Postgres (serve-store):
                                      │       • fs_*_agg (офлайн-агрегаты)
                                      │       • endpoint_status (наполнение TBD, §12)
                                      │       • strata_k (множители k50/k90)
                                      │       • model_artifact (бинарь LightGBM, грузится на старте)
                                      │       • audit_log (синхронный INSERT прогнозов)
                                      │
                                      └─▶ Predictor (LightGBM in-process; модель + strata_k из Postgres)

        Offline (serve в Greenplum не ходит):
            Greenplum (исходные данные Доставки)
              ├ Airflow batch_features_daily ─▶ Postgres (fs_*_agg)
              └ Airflow train_model          ─▶ Postgres (model_artifact + strata_k)   # v1: однократно
            endpoint_status ◀─ наполнение real-time-статусом — НЕ ОПРЕДЕЛЕНО (§12)
```

### 6.3 Компоненты

| Компонент | Назначение | Стек |
|---|---|---|
| HTTP API | Принимает запросы, валидирует, формирует ответ | FastAPI + Pydantic |
| Resolver | Дёргает Duet API по `table_name [+ endpoint_id]`, получает активные задачи с контекстом | httpx |
| Feature Builder | Собирает FeatureVector из payload Duet API + офлайн-агрегатов Feature Store | Python |
| Predictor | `ETAPredictor` интерфейс. v1: SingleModelPredictor (LightGBM L2 на log-таргете; p50/p90 через эмпирические множители `k50/k90`) | LightGBM |
| Audit Log writer | Синхронный INSERT в Postgres `audit_log` (§6.9); только по спрогнозированным задачам | psycopg |
| Feature Store (агрегаты) | Офлайн-агрегаты по таблицам/эндпоинтам/очередям, пересчёт батчами | Postgres |
| Serve store | `endpoint_status` (runtime, наполнение TBD §12), `strata_k`, `model_artifact` — serve-side чтение | Postgres |
| Source (история) | Исходные данные Доставки; источник батча и as-of обучения; serve не читает | Greenplum |
| Audit Log table | Append-only история инференсов, позже джойнится с фактом завершения для обучения и анализа | Postgres |
| Airflow DAGs | `batch_features` (агрегаты — раз в сутки); `train_model` — однократно/по требованию | Airflow |
| Model artifact | `model_artifact` (бинарь LightGBM, bytea) + `strata_k` (множители квантилей). Без версионирования в MVP. | Postgres |

### 6.4 Что НЕ берём в MVP (специально под низкие RPS и быстрый старт)

- Любой кэш (Redis / in-process) → в v1 не используем (единичные RPS)
- Kafka producer для аудита → синхронный INSERT в Postgres
- Stream Updater через Kafka → острые сигналы приходят в payload Duet API; состояние эндпоинта — из `endpoint_status` (§8.2)
- Runtime State Store как отдельный сервис → не нужен; runtime-состояние эндпоинта вынесено в таблицу `endpoint_status` (§8.2) в Postgres. Наполнение real-time-статусом — открытый вопрос (§12)
- Async параллелизм по задачам → последовательная обработка
- MLflow Model Registry → таблица `model_artifact` в Postgres (бинарь bytea)
- Версионирование моделей → один артефакт, откат через ручную замену строки `model_artifact` в Postgres (флаг `is_active`). В audit log пишем `model_loaded_at` для базовой идентификации.
- Канареечный деплой моделей → замена строки `model_artifact` в Postgres (флаг `is_active`) и перезапуск сервиса

### 6.5 Поток обработки запроса

1. HTTP API принимает `POST /v1/eta`
2. Resolver → Duet API `GET /tasks?table=...&active=true`: активные задачи + контекст (**без** статуса эндпоинта)
3. Если активных задач нет → `404` (в `audit_log` **не пишем**)
4. Для каждой задачи последовательно:
   - Feature Builder: контекст из payload + агрегаты `fs_*_agg` и `endpoint_status` из Postgres (healthy-импутация, если строки нет)
   - Если `endpoint_status.status` ∈ {`fail`, `pause`} → задача в `not_found[]`, пропуск (в v1 таблица пуста → `ok` → не срабатывает)
   - Predictor.predict() → `{raw, p50, p90}`
   - Поправка остатка через `elapsed` для всех активных статусов (§3.4)
   - Эвристический breakdown через `historic_wait_share`
5. INSERT в `audit_log` (Postgres) — по строке на каждую спрогнозированную задачу (§6.9)
6. Ответ клиенту

### 6.6 Runtime-фичи (упрощение под низкие RPS)

- **Острые сигналы** (длина очереди, приоритеты) — приходят прямо в payload Duet API на каждый запрос. Статус эндпоинта в payload Duet API **не используется** — берётся из таблицы `endpoint_status` (§8.2), и отсев `fail`/`pause` идёт по ней.
- **Состояние эндпоинта** (`recent_avg_duration_60m`, `error_rate_10m`, операционный `status`) — на serve читается из таблицы `endpoint_status` (§8.2). `task_status_history` даёт эти сигналы только исторически (для обучения), не «в моменте» → источник real-time-наполнения `endpoint_status` пока **открыт (§12)**.

### 6.7 Деплой

- Один контейнер, Uvicorn workers=1
- Health/readiness endpoints проверяют доступность Duet API и Postgres (serve-зависимости)
- Конфиг сервиса через env: `DUET_API_URL`, `SERVE_PG_DSN` (Postgres: `fs_*_agg`, `endpoint_status`, `strata_k`, `model_artifact`, `audit_log`). Greenplum-DSN нужен только офлайн-DAГам (Airflow), не сервису
- Структурное JSON логирование

### 6.8 Внешние зависимости и деградация

| Зависимость | Если недоступна |
|---|---|
| Duet API | `503` — критическая |
| Postgres `fs_*_agg` (агрегаты) | Глобальные дефолты (медианы по типам задач), точность падает, сервис работает |
| `endpoint_status` (пустой/недоступен) | healthy-импутация: `status=ok`, `error_rate=0`, скорость=baseline → прогноз нормального режима (сбоев «не видим»), fail/pause-отсев не срабатывает. В v1 таблица пустая (наполнение TBD, §12) — штатный режим старта |
| Postgres `audit_log` | Логируем ошибку, ответ клиенту не блокируется |
| Greenplum | Только офлайн: батч/обучение не обновляются; на serve **не влияет** (агрегаты уже в Postgres, модель+strata_k в памяти) |

### 6.9 Audit-лог (Postgres)

Назначение (§3.2c): контур «прогноз → факт → метрика» для оценки качества **статичной** модели, сбор обучающего датасета, дебаг.

**Хранилище — Postgres** (v1). При единичных RPS append-only лог в Postgres достаточен; отдельный ClickHouse избыточен.

**Политика записи:**
- Строка пишется **по факту прогноза**. Кэша в v1 нет → строка на каждый разрешённый в задачу запрос.
- `404` / `503` (прогноза нет) — **не пишем** (для ops такие случаи идут в access-лог, §6.7).
- Поллинг → по строке на тик; для метрик качества дедуп до одной строки на задачу в аналитическом запросе.
- Факт (`actual_total`) в строку не пишется — берётся join'ом `task_id → task_status_history` после завершения задачи.

**DDL:**

```sql
CREATE TABLE audit_log (
    inference_id          uuid PRIMARY KEY,
    inference_ts          timestamptz       NOT NULL,  -- as_of прогноза
    table_name            text              NOT NULL,
    req_endpoint_id       int,
    task_id               bigint            NOT NULL,
    super_task_id         bigint,
    endpoint_id           int               NOT NULL,
    queue_id              int,
    task_status           text              NOT NULL,   -- new/ready/running на момент прогноза
    task_type             text,
    task_sub_type         text,
    created_dttm          timestamptz       NOT NULL,
    features              jsonb             NOT NULL,    -- FeatureVector
    raw_seconds           double precision  NOT NULL,
    p50_seconds           double precision  NOT NULL,    -- = eta_seconds
    p90_seconds           double precision  NOT NULL,
    k50                   double precision,
    k90                   double precision,
    eta_wait              double precision,
    eta_exec              double precision,
    elapsed_seconds       double precision,
    endpoint_status_seen  text,
    queue_depth           int,
    low_history           boolean,
    model_loaded_at       timestamptz
);
CREATE INDEX ON audit_log (task_id);       -- join с фактом
CREATE INDEX ON audit_log (inference_ts);
```

---

## 7. Модели и обучение (секция 3 дизайна — согласована)

### 7.1 Таргет

- `y = log1p(T_total)`, где `T_total = status_changed_dttm` (при `status=done`) `− created_dttm` (сек). Лог гасит правый хвост распределения длительностей.
- Train только на `status=done`. Ретраи → берётся финальная успешная попытка. fail/cancel исключены из обучения.
- На инференсе `expm1(pred)` возвращает время в секундах.

### 7.2 Алгоритм и квантили

- Одна модель `LightGBM`, `objective=l2` на log-таргете. `raw = expm1(pred)` — сырой точечный прогноз (условное среднее в лог-пространстве).
- **Калибровка квантилей через эмпирические множители.** Не полагаемся на логнормальность распределения — оба квантиля калибруются множителями отношения `actual/raw`:
  - `p50 = raw × k50`, где `k50` = медиана `actual/raw` по страте;
  - `p90 = raw × k90`, где `k90` = 90-й перцентиль `actual/raw` по страте;
  - `eta_seconds = p50`. По построению `k90 ≥ k50` → quantile crossing невозможен.
- **Оценка множителей — out-of-sample.** `k50/k90` считаются по out-of-fold / holdout предсказаниям, **не по train** (иначе интервалы узкие и p90-coverage на проде просядет).
- **Страта и порог.** Иерархия страт: `endpoint_id → endpoint_type → global`. Множитель уровня берётся только при `n ≥ 50` наблюдений в страте, иначе поднимаемся на уровень выше.
- **Категориальные фичи.** Только низкокардинальные (`task_type`, `task_sub_type`, `endpoint_type`, `dump_type`) — через native categorical LightGBM. `endpoint_id` и `table_name` сырыми категориями **не** подаются (overfit на редких + ломаются на новых) — они входят только через агрегаты (§4.4). Unseen-категория на инференсе трактуется LightGBM как missing.
- `eta_breakdown.wait/exec` остаётся эвристикой через `historic_wait_share` (§3.2d) — модель единая, breakdown не требует отдельной модели.

### 7.3 Point-in-time correctness и семантика точки прогноза (обязательно)

- **Семантика фичей:** модель всегда видит «состояние системы в момент прогноза». Исторически точка прогноза одна — `created_dttm`, поэтому в train все фичи берутся as-of `created_dttm`. На инференсе точка прогноза = `now`, фичи = снимок на `now`. Правило одно и то же → нет train/serve skew.
- Каждая фича обучающей строки берётся **на момент `created_dttm`** задачи.
- Агрегаты (`avg_duration_by_*`, скользящие средние) считаются только по задачам, завершённым **строго до** `created_dttm` → нет утечки будущего.
- Runtime-снимок (`queue_depth`, `recent_avg_duration_60m`, `error_rate`) — as-of `created_dttm`.
- Тренировочный датасет строится джойном «задача × состояние-as-of-`created_dttm`».
- **Известное ограничение (v1, вариант A):** модель училась на снимках в момент СТАРТА задачи. Реакция на сбой, случившийся в СЕРЕДИНЕ выполнения, оценивается по аналогии со «сбоем на старте» — приближённо. Точную семантику «остаток при mid-flight состоянии» даёт v2 (вариант B: обучение на сэмплированных точках жизни задачи), который требует хранения time-series истории runtime-сигналов — заведено в секции 4/5.

### 7.4 Валидация

- **Time-based split**: train — старый период, holdout — последние 3–4 недели. Без random shuffle (иначе утечка по времени).
- Метрики: точечная — `MedAPE` + `MAE` (сек); интервал — **coverage p90** (доля `actual ≤ p90`, цель ≈90%) + pinball loss.
- **Baseline для побития**: наивный прогноз = историческая медиана по `(endpoint_id, task_sub_type)`. Модель уходит в прод только если улучшает MedAPE над baseline **на ≥10% относительных** на holdout (порог — параметр, уточняется по первым данным).

### 7.5 Cold start

- Отдельной модели нет. Работает иерархический fallback фичей-агрегатов: нет истории по таблице → `by_endpoint + sub_type` → `by_type` → глобальная медиана. Множители `k50/k90` берутся по **своей** страте (`endpoint_id → endpoint_type → global`, §7.2, порог `n ≥ 50`) — это отдельная иерархия, не путать с fallback'ом агрегатов.
- Совсем новая таблица без истории → опора на статику (`dump_size`, тип задачи) + агрегаты эндпоинта. Опциональный флаг `low_history` в `factors` ответа.

### 7.6 Обучение (однократное в v1)

- Модель обучается **один раз** на старте — на `done`-истории за последние 6 месяцев. Регулярного переобучения в v1 MVP нет (вынесено в v2, §12).
- Запуск — разовый/ручной (Airflow `train_model` по требованию, не по расписанию). Инкрементального/онлайн-обучения нет.
- **Гейт перед запуском в прод.** `train_model` гоняет валидацию (§7.4) и публикует артефакт, только если пройден порог над baseline. Не прошёл → не публикуем, разбираемся (бракованная модель в прод не уезжает).
- Артефакт в Postgres: `model_artifact` (бинарь LightGBM) + `strata_k` (множители `k50/k90` по стратам). Без версионирования (§3.2e); в audit log пишем `model_loaded_at`.
- ⚠️ Статичная модель со временем дрейфует (меняются объёмы данных, инфраструктура). В v1 деградацию ловим по тренду метрик качества и переобучаем вручную (§9.6); мониторинг дрейфа входных данных — v2 (§9.7).

---

## 8. Хранилище и батч-вычисление фичей (секция 4 дизайна — согласована)

### 8.1 Движки

- **Greenplum** — только **исходные/исторические данные Доставки** (`task`, `dump`, `endpoints`, `queues`, `task_status_history`). Источник для офлайн-батча и as-of обучения. На serve-пути сервис в Greenplum **не ходит**.
- **Postgres** — всё, что читается/пишется на serve: офлайн-агрегаты (`fs_*_agg`), `endpoint_status`, `strata_k`, `model_artifact`, `audit_log` (§6.9). Сервис на запросе работает только с Postgres (+ Duet API). Отдельный ClickHouse избыточен, S3 не нужен.

### 8.2 Состав хранилищ

**Postgres — всё для serve** (агрегаты пересчитываются батчем из Greenplum раз в сутки):

| Таблица (грейн) | Содержимое | Наполнение |
|---|---|---|
| `fs_table_agg` (`table_name`), `fs_endpoint_agg` (`endpoint_id`), `fs_queue_agg` (`queue_id`) | median/p90 duration, count, `historic_wait/exec_share` | раз в сутки (батч из Greenplum) |
| `endpoint_status` (`endpoint_id`) | операционный `status`, `recent_avg_duration_60m`, `error_rate_10m` | **не определено (§12)** |
| `strata_k` (`stratum_level`, `stratum_value`) | `k50`, `k90`, `n` | при `train_model` |
| `model_artifact` | бинарь LightGBM (bytea) | при `train_model` |
| `audit_log` | прогнозы (§6.9) | на каждый прогноз |

**Greenplum** хранит только исходные данные Доставки — читаются офлайн-батчем и as-of обучением (§8.3), на serve не участвуют.

Острые сигналы (`queue_depth`, `priority`) нигде не хранятся — приходят в payload Duet API на запрос (§6.6).

> **Состояние эндпоинта «в моменте» нельзя взять из `task_status_history`** — она годится только для исторической реконструкции на обучении (§8.3). Для serve нужна отдельная таблица `endpoint_status` с real-time-статусом. **Источник и механизм её наполнения пока не определены** — открытый вопрос (§12); до его решения serve-значения runtime-фичей эндпоинта недоступны. Операционный `status` используется для отсева `fail`/`pause`-задач (§2.4), не как фича модели.

**DDL `endpoint_status`** (Postgres; структура задана, наполнение — TBD):

```sql
CREATE TABLE endpoint_status (
    endpoint_id              int              NOT NULL,
    status                   text,             -- 'ok' | 'fail' | 'pause' | 'decline' (отсев fail/pause, §2.4)
    recent_avg_duration_60m  double precision, -- текущая скорость эндпоинта, сек
    error_rate_10m           double precision, -- текущая доля ошибок
    updated_at               timestamptz,      -- момент актуальности снимка
    PRIMARY KEY (endpoint_id)
);
-- НАПОЛНЕНИЕ НЕ ОПРЕДЕЛЕНО: источник real-time статуса эндпоинтов прорабатывается отдельно (§12).
```

**DDL `strata_k`** (Postgres; контракт между `train_model` и сервисом):

```sql
CREATE TABLE strata_k (
    stratum_level  text             NOT NULL,  -- 'endpoint' | 'endpoint_type' | 'global'
    stratum_value  text             NOT NULL,  -- '42' | 'greenplum' | '__all__'
    k50            double precision NOT NULL,  -- p50 = raw × k50
    k90            double precision NOT NULL,  -- p90 = raw × k90
    n              integer          NOT NULL,  -- размер страты (порог надёжности §7.2)
    updated_at     timestamptz      NOT NULL,
    PRIMARY KEY (stratum_level, stratum_value)
);
```

**DDL `model_artifact`** (Postgres; бинарь модели грузится сервисом на старте):

```sql
CREATE TABLE model_artifact (
    model_id     serial      PRIMARY KEY,
    model_blob   bytea       NOT NULL,    -- сериализованная LightGBM
    trained_at   timestamptz NOT NULL,
    loaded_at    timestamptz,             -- = model_loaded_at в audit_log
    is_active    boolean     NOT NULL DEFAULT true
);
```

Лукап на serve — иерархический fallback с порогом `n ≥ 50` (§7.2):

```python
def lookup_k(endpoint_id, endpoint_type):
    for level, value in [('endpoint',      str(endpoint_id)),
                         ('endpoint_type', endpoint_type),
                         ('global',        '__all__')]:
        row = strata_k.get((level, value))
        if row and row.n >= 50:
            return row.k50, row.k90
    # строка ('global', '__all__') существует всегда → fallback гарантирован
```

### 8.3 As-of для обучения (point-in-time, без утечки)

- Тренировочный датасет строит отдельный GP-запрос: для каждой `done`-задачи агрегаты и скользящие считаются из `task_status_history` **строго до `created_dttm`** (оконные функции).
- Текущие значения FS для обучения **не** используются (они для serve) — это отдельная ветка кода, но из того же источника.
- Все runtime-фичи (`recent_avg_duration_60m`, `error_rate_10m`, `queue_depth`) реконструируемы из истории **для обучения**.
- На **serve** эти runtime-сигналы эндпоинта читаются из `endpoint_status` (§8.2), а не из `task_status_history` — историческая таблица не отражает состояние «в моменте». Наполнение `endpoint_status` — открытый вопрос (§12).
- **Считаем он-лайн** в одноразовом `train_model` (§7.6) — тяжесть запроса некритична, это разовый батч. Материализация snapshot-истории фичей в v1 **не** делается, отложена в v2 (нужна для регулярного переобучения и варианта B, §12).
- **Leakage-тест (обязательно):** автопроверка, что ни одна фича обучающей строки не использует записи с `timestamp ≥ created_dttm`. Дешёвая страховка от самого опасного класса багов point-in-time.

### 8.4 DAГи Airflow

| DAG | Что делает | Частота |
|---|---|---|
| `batch_features_daily` | из Greenplum-источника считает агрегаты → пишет `fs_*_agg` в **Postgres** | раз в сутки (ночью) |
| `train_model` | as-of датасет (из Greenplum) → leakage-тест → обучение → гейт → публикация в **Postgres** (§7.6) | однократно (v1), по требованию |

Наполнение `endpoint_status` отдельным DAG-ом/процессом — не определено (§12).

### 8.5 Serve-time чтение

- Сервис читает агрегаты и `endpoint_status` из **Postgres** точечно по `(table_name, endpoint_id, queue_id)`; нет совпадения по ключу → иерархический fallback (§7.5). Greenplum на serve-пути не участвует.
- Кэша в v1 нет: каждый запрос — полный прогноз (единичные RPS, латентность с запасом, §6.1).
- При недоступности Postgres-агрегатов — глобальные дефолты, сервис работает (§6.8).

---

## 9. Observability и обработка ошибок (секция 5 дизайна — согласована)

### 9.1 Скоуп v1

- Только **метрики качества** (Postgres) + **operational** (Grafana/Prometheus). **Без алертов** (§1) — ревью вручную на дашборде.
- **Мониторинг дрейфа входных данных отложен в v2.** В v1 деградацию статичной модели ловим по тренду метрик качества (рост `MedAPE` / падение coverage → ручное переобучение).
- Автоалерты и авто-триггер переобучения — v2.

### 9.2 Метрики качества (Postgres)

- Источник: join `audit_log` (прогноз) → `task_status_history` (факт `done`) по `task_id`; дедуп до одной строки на задачу (прогноз, ближайший к `created_dttm`).
- Метрики (§7.4): `MedAPE`, `MAE`, `bias` (median signed error — недо/переоценка), coverage `p90`, pinball; + `baseline_medape` (медиана по `(endpoint_id, task_sub_type)`).
- Срезы: overall + `endpoint` / `task_type` / `task_sub_type`.

```sql
CREATE TABLE model_quality_metrics (
    metric_date     date    NOT NULL,
    segment_level   text    NOT NULL,   -- 'overall'|'endpoint'|'task_type'|'task_sub_type'
    segment_value   text    NOT NULL,   -- '__all__' | '42' | 'full' | ...
    n_tasks         int     NOT NULL,   -- размер выборки после дедупа (видно шум метрики)
    medape          double precision,
    mae             double precision,
    bias            double precision,   -- median signed error
    coverage_p90    double precision,
    pinball         double precision,
    baseline_medape double precision,   -- naive медиана для сравнения
    computed_at     timestamptz NOT NULL,
    PRIMARY KEY (metric_date, segment_level, segment_value)
);
```

### 9.3 Operational-метрики (Grafana / Prometheus)

Не в Postgres — Prometheus-скрейп FastAPI + Grafana:
- RPS, латентность p50/p99, доля ошибок (5xx), доля `404` (нет результата), **доля запросов с пустым `endpoint_status`** (runtime-фичи недоступны — дыра v1, §12).
- Health/readiness: Duet API, Greenplum, Postgres.

### 9.4 Обработка ошибок и fallback

Матрица деградации зависимостей — в §6.8 (source of truth): Duet API → `503`; Postgres `fs_*_agg` недоступны → глобальные дефолты; `endpoint_status` пуст → healthy-импутация (`ok`, `error_rate=0`, baseline); Postgres-audit → лог + ответ не блокируем; Greenplum (офлайн) → на serve не влияет; модель не грузится на старте → readiness fail.

### 9.5 DAG

- `metrics_daily` (Airflow, раз в сутки): join `audit_log` → факт, считает 9.2, пишет в `model_quality_metrics`.

### 9.6 Триггер переобучения (в v1 — ручной)

Модель статичная (§7.6). Решение о ручном перезапуске `train_model` принимается по тренду метрик качества (9.2) на дашборде. Раннее предупреждение через дрейф входных данных — v2.

### 9.7 Отложено в v2

- Мониторинг дрейфа входных данных (`drift_metrics`: PSI фичей, микс задач, доля `low_history`, новые эндпоинты).
- Автоматические алерты (пороги на качество/дрейф).
- Авто-триггер переобучения.

---

## 10. MVP scope и план релизов (секция 6 дизайна — согласована)

### 10.1 v1 — в скоупе

- API `POST /v1/eta` (`table_name [+ endpoint_id]` → `predictions[]` + `not_found[]`).
- Единая LightGBM (L2 на log-таргете), `p50/p90` через `k50/k90`.
- Обучение **однократно** на 6 мес истории, ручной запуск.
- Вариант A: полный `T_total` − `elapsed` для всех активных статусов.
- Хранилища: Greenplum (источник/история) + Postgres (агрегаты + serve-store).
- Без кэша / ClickHouse / S3 / Kafka / Redis; один инстанс.
- DAГи: `batch_features_daily`, `train_model` (однократно), `metrics_daily`.
- Эвристический breakdown wait/exec; `audit_log` (Postgres); метрики качества (Postgres) + ops (Grafana/Prometheus).

### 10.2 v1 — endpoint_status и реактивность

- Алгоритмы пишутся так, будто `endpoint_status` наполнен (статус + runtime читаются из таблицы, **не из Duet API**).
- В v1 таблица **пустая** → **healthy-импутация** (`status=ok`, `error_rate=0`, скорость=baseline) → прогноз нормального режима; fail/pause-отсев и runtime-реактивность по эндпоинту фактически не работают.
- Реактивность v1 = нагрузка очереди (`queue_depth`) + статика + суточные агрегаты.
- Наполнение `endpoint_status` real-time-статусом включается позже без смены контракта (§12).

### 10.3 v1 — НЕ в скоупе (явно)

runtime-реактивность по эндпоинту (до наполнения `endpoint_status`) · fail/pause-отсев (дремлет до наполнения) · агрегат `super_task` в ответе · дрейф-мониторинг · алерты · авто-переобучение · вариант B · каскадная/queueing модель · версионирование модели · честный breakdown · UI.

### 10.4 v2 — backlog

наполнение `endpoint_status` → runtime-реактивность + fail/pause · агрегация `super_task` (chain-level ETA в ответе) · drift monitoring + alerts + auto-retrain · вариант B + материализация истории фичей + регулярный retrain · декомпозиция wait/exec, queueing · версионирование + `model_version` в API + canary.

### 10.5 Порядок сборки v1

1. Каркас сервиса (FastAPI, конфиг, health/readiness) + API-контракт (Pydantic) + **заглушка-предиктор**
2. Resolver (Duet API) — контекст активных задач (без статуса эндпоинта)
3. Feature Builder — payload + `fs_*_agg` + `endpoint_status` (healthy-импутация) из Postgres; cold-start fallback; `low_history`
4. Offline: `batch_features_daily` (Greenplum→Postgres) + as-of training-запрос + **leakage-тест**
5. `train_model` однократно: LGB + `strata_k` + гейт vs baseline → Postgres
6. Predictor (загрузка `model_artifact`+`strata_k`, predict, elapsed-коррекция, breakdown) — замена заглушки
7. Запись `audit_log` (Postgres)
8. `metrics_daily` (качество) + дашборд
9. Деплой (контейнер, env `DUET_API_URL`+`SERVE_PG_DSN`, readiness)

### 10.6 DoD v1

- API по контракту (`predictions`/`not_found`, коды 200/404/503).
- Модель прошла гейт (бьёт baseline ≥10% MedAPE на holdout, §7.4) + leakage-тест зелёный.
- `audit_log` пишется; `metrics_daily` считает качество.
- Пустой `endpoint_status` → healthy-импутация, сервис не падает.
- Деплой воспроизводим (readiness: Duet API + Postgres).

---

## 11. Статус секций дизайна

- [x] **Секция 1 — API контракт.** Согласована (§5).
- [x] **Секция 2 — Архитектура.** Согласована (§6).
- [x] **Секция 3 — Модели и обучение.** Согласована (§7).
- [x] **Секция 4 — Хранилище и батч-вычисление фичей.** Согласована (§8).
- [x] **Секция 5 — Обработка ошибок, fallback, observability.** Согласована (§9).
- [x] **Секция 6 — MVP scope и план релизов.** Согласована (§10).

---

## 12. Открытые вопросы

- **Наполнение таблицы `endpoint_status` real-time-статусом эндпоинтов — не определено.** `task_status_history` даёт состояние только исторически (для обучения), не «в моменте». Источник и механизм загрузки прорабатываются позже; до решения serve-значения runtime-фичей эндпоинта недоступны.
- **Инструмент дашборда** для метрик качества (Superset?) — не зафиксирован. Метрики лежат в Postgres (`model_quality_metrics`), инструмент визуализации выбираем позже.
- v2 (вариант B — обучение на сэмплированных точках жизни задачи для точной реакции на mid-flight деградацию) требует хранения time-series истории runtime-сигналов (`queue_depth`, `error_rate`, `recent_avg_duration`) — оценить осуществимость в v2.
- Регулярное переобучение модели + материализация snapshot-истории фичей — отложены в v2 (v1 обучается однократно, §7.6). В v1 триггер переобучения ручной, по тренду метрик качества (§9.6).
- Мониторинг дрейфа входных данных, автоалерты, авто-триггер переобучения — отложены в v2 (§9.7).

_Закрыто в секции 3:_ алгоритм (LightGBM, L2 на log-таргете), квантили (point + эмпирический p90), обучение однократное в v1 на окне 6 мес (§7.6), cold start (иерархический fallback фичей).
_Закрыто в секции 4:_ движок Feature Store (Greenplum), as-of вычисление фичей, отказ от `endpoint.status` как фичи (`fail`/`pause` вне скоупа → `not_found`).
_Закрыто в секции 5:_ observability — только метрики (без алертов, §1); качество в Postgres, ops на Grafana/Prometheus; дрейф отложен в v2._
