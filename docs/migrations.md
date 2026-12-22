# Переход с очереди PostgreSQL

Эта инструкция рассчитана на Kivora с OpenBao и Alembic `adb416c9c41d`. Для версии с общей ролью PostgreSQL сначала пройдите [перенос старой установки](openbao.md#переход-с-предыдущей-версии) на отдельном томе. Для пустой БД используйте [первый запуск](../README.md#backend-в-docker-compose).

## Перед обновлением

1. Сохраните ревизию кода, имя проекта Compose, набор файлов, настройки, пути томов и AppRole. Сверьте `docker compose ps -a` и `docker compose config --volumes`. Смена имени проекта по умолчанию подключит другие тома.
2. Остановите приём изменений на прокси, включая webhook. Зафиксируйте требующие повторной отправки доставки. Остановите старые API и воркеры командой `docker compose stop api worker`. Не запускайте одновременно старый опрос `sync_jobs` и новых потребителей.
3. Сделайте [согласованные копии PostgreSQL и Raft](openbao.md#резервное-копирование-и-восстановление). На этом этапе старого сервиса `outbox` ещё нет. Пропустите возобновление записи из примера резервного копирования. Проверьте восстановление на отдельном хосте, сохраните число пользователей, проектов, изменений и заданий по статусам.

```sh
docker compose exec -T db psql -U postgres -d kivora -c \
  'SELECT status,count(*) FROM sync_jobs GROUP BY status ORDER BY status'
```

## Обновление существующего тома

Выполняйте команды из новой версии в том же Compose-проекте. Сохраните прежние `KIVORA_UID` и `KIVORA_GID`. Ниже используется доступ оператора через локальный порт 8200 и стандартный каталог удостоверений. Для TLS передавайте `--ca "$TLS_DIR/ca.crt"` до подкоманды. При другом порте используйте `--port`. Нужен администратор с полномочиями на политики, AppRole и KV, включая роль `db`.

```sh
uv sync --locked
export IDENTITIES_DIR="${IDENTITIES_DIR:-./secrets/openbao}"
docker compose config --quiet
docker compose up -d openbao
docker compose exec openbao bao status
```

Проверьте `Initialized true`, `Sealed false` и активное состояние узла. Если он закрыт, выполните [unseal](openbao.md#инициализация-и-unseal). Не инициализируйте существующую установку заново.

```sh
uv run --locked python ops/openbao/admin.py configure
uv run --locked python ops/openbao/admin.py seed-postgres
uv run --locked python ops/openbao/admin.py seed-services
for role in db rabbitmq redis outbox; do
  uv run --locked python ops/openbao/admin.py issue "$role" --directory "$IDENTITIES_DIR"
done
docker compose build db migrate
docker compose up -d --wait db
docker compose exec -T db bash -s < ops/postgres/upgrade-outbox.sh
docker compose run --rm --no-deps migrate alembic upgrade head
docker compose run --rm --no-deps migrate alembic check
```

`configure` обновляет политики. Обе команды `seed` создают только отсутствующие записи с CAS 0. Проверьте, что прежние пароли PostgreSQL присутствуют в KV до обновления. Автоматическая генерация пропущенного пароля не изменит уже созданную роль. `issue` заменяет файлы конкретной роли. Сохраните accessor каждого нового SecretID, отзовите заменённые удостоверения и временное удостоверение `db` после проверки. Не передавайте пароль БД или токен оператора в Compose.

Скрипт [upgrade-outbox.sh](../ops/postgres/upgrade-outbox.sh) выполняется в контейнере БД с локальным сокетом PostgreSQL. Он читает пароль через AppRole `db` и создаёт `kivora_outbox` в одной транзакции с установкой пароля. Если роль уже есть, пароль не меняется. Для нового тома это делает штатная инициализация. Alembic выдаёт издателю чтение outbox и право менять только поля доставки.

## Что меняется в данных

`b82e5903fc14` создаёт `outbox` и заполняет его через соединение `sync_jobs` с `repositories`. Уникальность пары типа события и UUID задания и `ON CONFLICT DO NOTHING` защищают от повторного создания. История и счётчики попыток сохраняются.

| Состояние до перехода | Первая доставка |
| --- | --- |
| `queued` | В `available_at` или сразу, если срок наступил |
| `retrying` | С сохранением срока ожидания |
| `running` с живой арендой | После `lease_until`, с новым UUID аренды |
| `running` с истёкшей или отсутствующей арендой | Сразу, с проверкой числа попыток |
| `succeeded`, `failed` | Нового события нет |

`d728a58b0421` создаёт `sync_requests`. Повтор `POST …/syncs` с тем же UUID в `Idempotency-Key`, в том же пространстве и от того же пользователя возвращает исходное задание даже после перезапуска Redis. Операция задана таблицей, хеш запроса включает проект и репозиторий. Изменение цели с тем же ключом даёт 409. Запись сохраняется вместе с историей. Для нового осознанного запуска генерируйте новый UUID.

До старта издателя проверьте, что запрос возвращает ноль.

```sql
SELECT count(*)
FROM sync_jobs j
LEFT JOIN outbox o ON o.aggregate_id = j.id
                  AND o.event_type = 'repository.sync.requested'
WHERE j.status IN ('queued','running','retrying') AND o.id IS NULL;
```

## Запуск и проверка

```sh
docker compose up -d --wait redis rabbitmq
docker compose up -d --wait outbox
docker compose up -d --wait worker api
docker compose ps -a
curl -fsS http://127.0.0.1:8000/health/ready
```

Сверьте число объектов, статусы старых заданий, `published_at`, очереди и DLQ по [командам диагностики](rabbitmq.md#сеть-и-диагностика). Проверьте вход, доступ к прежним проектам, ручной запуск и запись изменений на разрешённом репозитории. Возобновите трафик, повторите пропущенные доставки GitHub. Для обновлённой версии интерфейса выполните `npm ci` и `npm run build` в `frontend/`.

## Восстановление доставки

После потери данных брокера простое восстановление PostgreSQL может оставить уже подтверждённые, но не завершённые сообщения без доставки. Сначала восстановите [БД и OpenBao](openbao.md#резервное-копирование-и-восстановление). Остановите API, publisher и все worker. При восстановлении на другой момент времени используйте отдельный пустой брокер и чистый Redis, сохраните старые тома и DLQ для диагностики. После проверки согласованности данных выполните от имени владельца миграций в восстановленной БД

```sql
BEGIN;
UPDATE outbox o
SET published_at = NULL,
    available_at = CASE WHEN j.status = 'running'
                        THEN coalesce(j.lease_until, now())
                        ELSE j.available_at END
FROM sync_jobs j
WHERE o.event_type = 'repository.sync.requested'
  AND o.aggregate_id = j.id
  AND j.status IN ('queued','running','retrying');
COMMIT;
```

Проверьте нулевое число пропущенных событий предыдущим запросом. При отсутствующих строках проверьте версии и целостность дампа до запуска. Запустите процессы в порядке выше. События сохраняют ID, возможная повторная доставка безопасна для завершённых проходов. Утерянные сообщения DLQ этот запрос не воссоздаёт.

## Возврат

До допуска новых записей можно вернуться к проверенной паре резервных копий и прежнему коду в отдельном проекте. После появления новых данных сначала остановите запись и все фоновые процессы и сделайте ещё одну согласованную копию. Возврат к старому дампу без переноса новых изменений приведёт к их потере.

Для возврата к версии `adb416c9c41d` с текущими бизнес-данными сохраните отдельный дамп обеих новых таблиц. Только после проверки этой копии и согласования утраты гарантий идемпотентности новой версии выполните `docker compose run --rm --no-deps migrate alembic downgrade adb416c9c41d` текущим образом. Downgrade удаляет `sync_requests` и `outbox`. Задания и история остаются. Верните прежний код и запустите старые API и worker. Старый worker подберёт незавершённые задания с учётом срока аренды. Не запускайте publisher. При следующем переходе изолируйте прежний брокер и сохраните его для разбора очередей. Никогда не применяйте `down -v` к рабочему проекту.
