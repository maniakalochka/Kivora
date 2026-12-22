# OpenBao в Kivora

OpenBao запускается раньше остальных сервисов. На новом диске нужны ручная инициализация, unseal и настройка прав. На существующем диске после остановки нужен только unseal. Потеря тома Raft или необходимого числа долей ключа без резервной копии означает потерю доступа к зашифрованным данным.

В примерах команды выполняются из корня Kivora на хосте с Docker. Используйте один и тот же Compose project и набор файлов на всех этапах. Для разработки подойдёт [запуск из README](../README.md#backend-в-docker-compose). Для сервера начните с раздела [Production](#production).

## Инициализация и unseal

Проверьте состояние узла.

```sh
docker compose exec openbao bao status
```

| Состояние | HTTP `/v1/sys/health` | Действие |
| --- | --- | --- |
| `Initialized false` | 501 | Для нового окружения выполнить init один раз. Для существующего проверить подключение тома |
| `Sealed true`, узел инициализирован | 503 | Внести доли ключа |
| Активный узел | 200 | Можно выдавать права и запускать приложения |

Проверка Compose использует [bao status](https://openbao.org/docs/commands/status/). Закрытый узел возвращает код 2. Состояние `unhealthy` до unseal ожидаемо. Не запускайте первый `up openbao` с флагом `--wait`.

Для одноразового локального стенда без реальных данных в приватном терминале достаточно одной доли.

```sh
docker compose exec openbao bao operator init -key-shares=1 -key-threshold=1
```

Сразу поместите долю и начальный токен в раздельные защищённые хранилища за пределами проекта. Не записывайте сеанс терминала. На сервере используйте PGP по инструкции ниже.

Выполните команду unseal столько раз, сколько долей требует порог. Каждый хранитель вводит свою долю в скрытом приглашении. Не указывайте её аргументом команды.

```sh
docker compose exec openbao bao operator unseal
docker compose exec openbao bao status
```

После выбора лидера дождитесь `Sealed false` и `HA Mode active`. Теперь можно выполнить `setup`. Если после обычного перезапуска узел показывает `Initialized false`, остановитесь и проверьте имя проекта, диск и том `bao-data`.

## Production

В комплекте один узел [OpenBao 2.7.4](https://github.com/openbao/openbao/releases/tag/v2.7.4) с Raft. Образ [ghcr.io/openbao/openbao](https://github.com/openbao/openbao/pkgs/container/openbao) закреплён по версии и digest. Оба профиля запускают обычный сервер. В production используется [TLS-конфигурация](../ops/openbao/production.hcl). Один узел требует окна обслуживания при остановке.

1. Подготовьте защищённый хост, зашифрованный диск, отключённый или зашифрованный swap и ограниченный доступ к Docker. Используйте отдельную непривилегированную учётную запись для установки. Не давайте пользователям контейнеров доступ к сокету Docker.
2. Вне репозитория разместите `ca.crt`, `server.crt` с цепочкой и `server.key`. Сертификату нужны SAN `DNS:openbao` для контейнеров и `IP:127.0.0.1` для локального оператора. CA должен разрешать подпись сертификатов. Дайте доступ к приватному ключу только процессу OpenBao (UID 100 в закреплённом образе). Приложения получают только CA. В том же каталоге подготовьте `rabbitmq.crt` и `rabbitmq.key` с SAN `DNS:rabbitmq`, `redis.crt` и `redis.key` с SAN `DNS:redis`. Приватные ключи должны быть доступны соответствующим серверным UID 100 и 999. Используйте раздельные ключи и сертификаты. В CA нужны Basic Constraints CA и Key Usage для подписи, в выданных сертификатах — Authority Key Identifier. Клиенты проверяют цепочку и имя узла. Закрытый ключ CA на этот хост не копируют.
3. Укажите в `.env` реальные HTTPS-адреса `PUBLIC_URL` и `FRONTEND_URL`. Выставьте TLS на входном прокси API. Для Kivora Self-hosted оставьте `DEPLOYMENT_MODE=self-hosted`. Режим `cloud` также требует TLS к OpenBao.
4. Замените пути на свои и подготовьте каталоги. Для `IDENTITIES_DIR` подходит выделенный tmpfs с повторной выдачей AppRole после перезагрузки или защищённый зашифрованный диск. Права каталогов ролей 0700, файлов 0400. На хосте с SELinux настройте доступ к этим монтированиям.

```sh
umask 077
export TLS_DIR=/etc/kivora/tls
export IDENTITIES_DIR=/var/lib/kivora/identities
export KIVORA_UID=$(id -u) KIVORA_GID=$(id -g)
export COMPOSE_FILE=compose.yaml:compose.production.yaml:compose.operator.yaml
uv sync --locked
docker compose config --quiet
docker compose up -d openbao
```

Базовые файлы Compose не публикуют порт OpenBao. Операторский файл добавляет `127.0.0.1:8200` на хосте. Используйте его только на доверенной машине. При удалении файла из набора Compose пересоздаст контейнер, после чего потребуется повторный unseal. Для постоянной работы без порта используйте `compose.yaml:compose.production.yaml` и закрытый административный канал. PostgreSQL по умолчанию не публикуется.

### Первичная настройка сервера

Пример [инициализации](https://openbao.org/docs/commands/operator/init/) для пяти хранителей с порогом три. Используйте локальный CLI `bao` той же версии и проверенные открытые PGP-ключи получателей в бинарном формате. Закрытые PGP-ключи остаются у хранителей. Указанные файлы находятся в защищённом каталоге вне проекта.

```sh
export BAO_ADDR=https://127.0.0.1:8200
export BAO_CACERT="$TLS_DIR/ca.crt"
export PGP_DIR=/etc/kivora/recipients
bao operator init -key-shares=5 -key-threshold=3 \
  -pgp-keys="$PGP_DIR/1.gpg,$PGP_DIR/2.gpg,$PGP_DIR/3.gpg,$PGP_DIR/4.gpg,$PGP_DIR/5.gpg" \
  -root-token-pgp-key="$PGP_DIR/initial-admin.gpg"
```

Раздайте зашифрованные доли адресатам в порядке перечисления. Хранители декодируют свои значения из Base64, расшифровывают их локально через GPG и по очереди проводят [unseal](#инициализация-и-unseal). Начальный root-токен расшифровывает отдельный администратор. Не сохраняйте расшифрованные значения в файлах, переменных Compose или истории команд.

```sh
uv run --locked python ops/openbao/admin.py --ca "$TLS_DIR/ca.crt" setup --directory "$IDENTITIES_DIR"
docker compose up --build -d --wait api worker outbox
docker compose ps -a
curl -fsS http://127.0.0.1:8000/health
```

Команда [setup](../ops/openbao/admin.py) работает только после ручного unseal. Она включает KV v2 на `kivora/`, Transit и AppRole, создаёт два неэкспортируемых ключа с `derived=true`, загружает [политики](../ops/openbao/policies), генерирует пароли БД, RabbitMQ, Redis и ключ для идентификаторов лимитов. Она выдаёт семь пар RoleID/SecretID. Сохраните выведенные SecretID accessor в журнале выдачи для последующего отзыва. Это идентификаторы, с которыми нельзя войти в OpenBao.

Для частичного повтора используйте подкоманды `configure`, `seed-postgres`, `seed-services` и `issue <роль>`. Первая применяет правила из репозитория, обе команды `seed` создают отсутствующие записи с CAS 0, последняя заменяет файлы конкретной роли. Для всех команд на сервере передавайте `--ca "$TLS_DIR/ca.crt"` до подкоманды, а для `setup` и `issue` ещё и `--directory "$IDENTITIES_DIR"` после неё. Флаг `--port` задаёт нестандартный порт. Для разработки по HTTP на loopback опустите `--ca`. По умолчанию файлы попадут в `secrets/openbao`.

### Полномочия оператора

Перед отзывом начального токена настройте и проверьте отдельный доступ администраторов и процедуру аварийного восстановления. Для повседневных операций можно привязать политику `kivora-operations` к персональной учётной записи. Она позволяет выпускать удостоверения рабочих процессов, менять секреты GitHub и поворачивать ключи. Защищайте её как привилегированную. Она не даёт прав на настройку политик, снимки, просмотр токенов и выдачу роли `db`.

Пример для нового выделенного узла с [userpass](https://openbao.org/docs/api/auth/userpass/). Используйте Bash без отладки и записи сеанса. В production CLI на хосте должен использовать указанные выше `BAO_ADDR` и `BAO_CACERT`. Локально без CLI можно открыть `docker compose exec openbao sh` и выполнить команды внутри контейнера. Замените `operator-name` именем сотрудника.

```sh
set +x
read -rs initial_token
BAO_TOKEN="$initial_token" bao auth enable userpass
read -rs operator_password
printf '%s' "$operator_password" | BAO_TOKEN="$initial_token" bao write \
  auth/userpass/users/operator-name password=- token_policies=kivora-operations \
  token_ttl=10m token_explicit_max_ttl=30m
unset operator_password
```

Первая команда `read` ждёт начальный токен, вторая — уникальный пароль оператора. Оба ввода скрыты. Если userpass уже подключён, пропустите `auth enable`. В другом терминале проверьте вход, например через `issue rewrap`. Команда с `--user` получает временный токен и отзывает его при выходе. Без `--user` утилита запросит действующий токен вручную.

```sh
uv run --locked python ops/openbao/admin.py --ca "$TLS_DIR/ca.crt" --user operator-name \
  issue rewrap --directory "$IDENTITIES_DIR"
```

После проверки административного доступа в первом терминале отзовите начальный токен.

```sh
BAO_TOKEN="$initial_token" bao token revoke -self
unset initial_token
```

Для аварийного восстановления привилегий предусмотрена процедура [operator generate-root](https://openbao.org/docs/commands/operator/generate-root/) с кворумом хранителей. Новый временный root-токен также отзовите по окончании работ.

## Доступ сервисов

| AppRole с префиксом `kivora-` | Права |
| --- | --- |
| `db` | Шесть паролей PostgreSQL на время создания нового кластера |
| `migrate` | Только свой пароль. В PostgreSQL создаёт таблицы и назначает права |
| `api` | `postgres/api`, `redis/api`, `redis/rate-key`, GitHub App, OAuth, webhook, шифрование обоими ключами и расшифровка GitHub |
| `worker` | `postgres/worker`, `rabbitmq/worker`, `redis/worker` и приватный ключ GitHub App для installation token |
| `rewrap` | Свой пароль и rewrap двух ключей без расшифровки |
| `connector` | Расшифровка пользовательских ключей интеграций. По умолчанию удостоверение не выпускается |
| `outbox` | Только `postgres/outbox` и `rabbitmq/publisher` |
| `rabbitmq` | Одноразовый процесс подготовки RabbitMQ. Читает только `rabbitmq/admin`, `rabbitmq/publisher` и `rabbitmq/worker` |
| `redis` | Одноразовый процесс подготовки ACL. Читает только `redis/api` и `redis/worker` |

```mermaid
sequenceDiagram
    participant O as Оператор
    participant B as OpenBao
    participant S as Процесс
    participant D as Сервер БД или брокер
    O->>B: Настроить KV, Transit и AppRole
    O->>S: Смонтировать только RoleID и SecretID этой роли
    S->>B: AppRole login
    B-->>S: Короткоживущий токен
    S->>B: Чтение разрешённого пути KV
    B-->>S: Значение в памяти процесса
    S->>D: Подключение под своей учётной записью
    S->>B: Продление или отзыв токена
```

При запуске `rabbitmq-init` и `redis-init` создают файлы, содержащие только хеши паролей и параметры сервера. Для RabbitMQ применяются [импорт definitions](https://www.rabbitmq.com/docs/definitions) и [формат хеша RabbitMQ](https://www.rabbitmq.com/docs/passwords). Клиенты не получают файлы provisioning. Для чтения удостоверения и смены владельца нового файла одноразовые контейнеры работают от root внутри контейнера. Им не передают root-токен OpenBao. Эти сервисы зависят только от открытого OpenBao. После записи конфигурации процесс отзывает свой токен.

У каждой роли своя директория, смонтированная только для чтения. Контейнеры не получают весь каталог `secrets/`. Не переносите удостоверения в образ или переменные окружения. При разнесении узлов доставляйте SecretID через защищённый канал с [response wrapping](https://openbao.org/docs/concepts/response-wrapping/), распаковывая его на целевом хосте. Для разных реплик выпускайте отдельные SecretID.

При первом запуске [bootstrap](../ops/postgres/bootstrap.sh) обращается к OpenBao до запуска PostgreSQL. Пароли лежат в tmpfs с ограниченными правами. Пароль администратора передаётся через `POSTGRES_PASSWORD_FILE`, роли приложений получают пароли через `psql \password`. Скрипт отзывает токен, после инициализации удаляет файлы. На существующем томе повторной установки паролей нет. Отзовите SecretID роли `db` после успешного запуска. До истечения его срока доступ к каталогу на хосте особенно важен.

### Замена и отзыв

[AppRole](https://openbao.org/docs/api/auth/approle/) выдаёт токен на 10 минут с пределом в час. Перед очередной операцией после 75% TTL клиент запрашивает продление. После истечения срока он читает файлы заново. SecretID живёт 30 дней, для первичного запуска БД — час. Заменяйте его заранее. Для плановой замены выпустите новую пару, проверьте вход после перезапуска соответствующего процесса и отзовите прежний SecretID по сохранённому accessor.

```sh
uv run --locked python ops/openbao/admin.py --ca "$TLS_DIR/ca.crt" --user operator-name \
  issue worker --directory "$IDENTITIES_DIR"
docker compose restart worker
uv run --locked python ops/openbao/admin.py --ca "$TLS_DIR/ca.crt" --user operator-name \
  revoke worker "$OLD_ACCESSOR"
```

При компрометации изолируйте узел. Сначала отзовите SecretID, затем уже выданные токены. Команда ниже затрагивает **все реплики выбранной роли**. Для неё нужен отдельный администратор с правами `list, sudo` на `auth/token/accessors` и `update` на `auth/token/lookup-accessor`, `auth/token/revoke-accessor`.

```sh
uv run --locked python ops/openbao/admin.py --ca "$TLS_DIR/ca.crt" revoke-sessions worker
```

Замените доступные роли секреты в исходной системе и KV, завершите старые сеансы БД, выдайте новую пару на чистом хосте. Для PostgreSQL согласуйте смену пароля в `psql` через `\password kivora_worker` с записью нового значения через `put postgres/worker`. Изменение KV само по себе пароль PostgreSQL не меняет. Новые соединения получают актуальную версию из KV.

## Секреты интеграций

Все записи используют поле `value`. Утилита читает однострочные значения скрытым вводом, для PEM принимает путь к защищённому файлу. Не помещайте значения в аргументы команды. Вариант для разработки с отдельным оператором показан ниже.

```sh
uv run --locked python ops/openbao/admin.py --user operator-name put github/private-key --file /secure/github-app.pem
uv run --locked python ops/openbao/admin.py --user operator-name put github/oauth
uv run --locked python ops/openbao/admin.py --user operator-name put github/webhook
```

В production добавьте флаг CA. Убедитесь, что webhook secret совпадает со значением в GitHub App. После ротации проверьте получение installation token и подпись тестовой доставки, затем отзовите старый ключ у поставщика. Ограничьте доступ к предыдущим версиям [KV v2](https://openbao.org/docs/api/secret/kv/kv-v2/).

| Путь относительно `kivora/` | Содержимое |
| --- | --- |
| `postgres/{postgres,migrate,api,worker,rewrap,outbox}` | Отдельные пароли СУБД |
| `github/private-key`, `github/oauth`, `github/webhook` | PEM, OAuth client secret и секрет HMAC |
| `redis/api`, `redis/worker`, `redis/rate-key` | Пароли ACL и отдельный HMAC-ключ API |
| `rabbitmq/publisher`, `rabbitmq/worker`, `rabbitmq/admin` | Пароли пользователей vhost `kivora` |
| `jwt/signing`, `llm/system` | Ключ сервиса подписи и системный API key |
| `oauth/<provider>`, `integrations/<provider>/<name>` | Секреты новых системных интеграций |

Пути для будущих компонентов создают при подключении потребителя. Выдавайте право `read` на конкретный путь `kivora/data/…`. Для входа пользователей используются сессионные cookie, для JWT GitHub — ключ приложения. Пользовательские API keys хранятся отдельно от системных.

## Ротация RabbitMQ и Redis

Понадобится оператор с правами чтения и записи конкретного пути KV. Политика повседневной работы `kivora-operations` этих прав не даёт. Запланируйте окно обслуживания, проверьте сохранность предыдущей версии и доступность AppRole одноразового сервиса. Остановите клиентов и обновите пароль вместе с серверной конфигурацией. Команда `rotate-service` читает текущую версию, создаёт случайное значение через CAS и выводит только номер версии. Старые соединения и файлы автоматически не меняются.

Пример для publisher в локальном профиле. Для worker или admin меняется последний аргумент `rotate-service`. В production указывайте `--ca "$TLS_DIR/ca.crt"` перед подкомандой.

```sh
docker compose stop worker outbox
uv run --locked python ops/openbao/admin.py rotate-service rabbitmq/publisher
docker compose run --rm --no-deps rabbitmq-init
docker compose restart rabbitmq
docker compose up -d --wait worker outbox
```

Новая конфигурация загружается при перезапуске RabbitMQ с тем же томом. Проверьте готовность, вход новых клиентов и доставку тестового задания. Для Redis доступны `redis/api` и `redis/worker`.

```sh
docker compose stop api worker
uv run --locked python ops/openbao/admin.py rotate-service redis/api
docker compose run --rm --no-deps redis-init
docker compose restart redis
docker compose up -d --wait api worker
curl -fsS http://127.0.0.1:8000/health/ready
```

Возобновляйте трафик после проверки входа. При ошибке оставьте клиентов остановленными, восстановите прежнее значение из версии KV в новую версию, повторите bootstrap и перезапуск. При компрометации выпустите ещё одно новое значение. Ротация `redis/rate-key` меняет все пространства ключей счётчиков. Планируйте её отдельно, одновременно перезапускайте все реплики API и учитывайте сброс лимитов. Перезапуск Redis также сбрасывает все текущие бюджеты.

## Ротация Transit

[Transit](https://openbao.org/docs/api/secret/transit/) использует ключи `kivora-github` и `kivora-credentials`. Перед ротацией сделайте резервные копии. Поворот выполняет оператор. Перезапись строк выполняет роль `rewrap`. При необходимости сначала выпустите её SecretID.

```sh
uv run --locked python ops/openbao/admin.py --ca "$TLS_DIR/ca.crt" --user operator-name rotate kivora-credentials
docker compose run --rm --no-deps rewrap credentials 2
```

Вместо `2` подставьте полученную версию. Для второго ключа используйте `rotate kivora-github` и `rewrap github <версия>`. Новые записи сразу шифруются последней версией. Предыдущие читаются, пока разрешены старые версии. Rewrap обрабатывает до 25 строк за транзакцию, сохраняя контекст. При ошибке текущая транзакция откатывается, команду можно повторить. Повторный проход по обработанным строкам возвращает ноль.

Сделайте новый снимок после ротации. Не поднимайте `min_decryption_version` и не удаляйте старые версии, пока остаются зависимые записи или резервные копии. Защитите снимок так же, как сам сервер OpenBao.

## Резервное копирование и восстановление

Резервируйте вместе PostgreSQL и Raft. Для согласованной копии остановите запись, дождитесь завершения текущих задач, приостановите ротацию и выпуск новых удостоверений. Сначала сделайте дамп БД, затем снимок Raft, содержащий все версии ключей для этого дампа. Храните копии раздельно, зашифрованными и вне хоста. Отдельно сохраняйте несекретную конфигурацию, исходную версию приложения, политики, цепочку сертификатов и регламент доступа к долям.

Пример для Bash и локального CLI `bao` на административном хосте. Задайте `BACKUP_DIR` на защищённом диске и используйте новый каталог на каждую пару копий. Нужны краткоживущий административный токен с правом чтения `sys/storage/raft/snapshot` и доступ к локальному сокету БД.

```sh
umask 077
set +x
mkdir -m 700 "$BACKUP_DIR"
docker compose stop api worker outbox
docker compose exec -T db pg_dump -U postgres -Fc --no-owner --no-acl kivora > "$BACKUP_DIR/kivora.dump"
read -rs backup_token
BAO_TOKEN="$backup_token" bao operator raft snapshot save "$BACKUP_DIR/bao.snap"
unset backup_token
docker compose start api worker outbox
```

Проверяйте коды завершения и регулярно восстанавливайте копии на изолированном стенде. Не запускайте на нём обработку входящих событий и фоновые обращения к реальному GitHub.

1. Остановите все процессы записи. Сохраните текущее состояние отдельно. Проверьте контрольные суммы и совместимость версий. Если исправный Raft просто закрыт, достаточно unseal.
2. На активном изолированном узле с теми же ключами выполните `bao operator raft snapshot restore "$BACKUP_DIR/bao.snap"` с правами восстановления. На полностью новом диске сначала временно инициализируйте и откройте новый узел с защищёнными долями. Только при намеренной замене ключей на ключи из проверенного снимка используйте `restore -force`. Эта опция отключает проверку соответствия ключей. После восстановления понадобятся **исходные** доли от снимка и административный доступ из восстановленного состояния.
3. Дождитесь выбора лидера, при необходимости проведите unseal. Проверьте политики, активные токены и актуальность SecretID. Снимок может вернуть ранее отозванные права. Повторите отзывы после даты снимка и выпустите новые пары. Не запускайте `seed-postgres` поверх восстановленной конфигурации.
4. Восстановите PostgreSQL в пустую базу по инструкции ниже. При создании нового тома выпустите временную роль `db` и запустите только сервис БД. Проверьте совпадение паролей KV с состоянием сервера.
5. При восстановлении на новом брокере выполните [восстановление доставки](migrations.md#восстановление-доставки). Проверьте `alembic check`, `/health`, вход и расшифровку контрольной записи своего пространства без печати секрета. Верните трафик и воркеры после проверки. Утраченную версию Transit нельзя заменить созданием нового ключа с тем же именем.

## Переход с предыдущей версии

Для установки с OpenBao и отдельными ролями PostgreSQL используйте [переход на RabbitMQ](migrations.md). Этот раздел описывает более раннюю установку, которая использовала общую роль БД. Инициализация официального образа PostgreSQL не создаёт новые роли в непустом томе. Для перехода используйте новый проект Compose и отдельный том. Прежний проект оставьте остановленным до сверки.

1. В старой версии остановите API и воркер. Получите дамп с прежним владельцем БД. Для стандартной конфигурации команда выглядит так.

```sh
umask 077
docker compose stop api worker
docker compose exec -T db pg_dump -U kivora -Fc --no-owner --no-acl kivora > "$BACKUP_DIR/kivora.dump"
```

2. Перенесите в новый `.env` только параметры из [примера](../.env.example). Создайте отдельный проект, например `export COMPOSE_PROJECT_NAME=kivora-next`. Поднимите OpenBao, выполните init, unseal и setup. Перенесите ключи GitHub в KV через скрытый ввод и `--file`. После проверки отзовите старые значения и удалите их из старой конфигурации. Не передавайте старый файл окружения в контейнеры.
3. В новом проекте поднимите только пустую БД, восстановите дамп от имени владельца миграций и примените новую схему. Эти же команды подходят для восстановления из резервной копии на чистом томе с уже восстановленным Raft.

```sh
docker compose up --build -d --wait db
docker compose exec -T db pg_restore -U postgres -d kivora --no-owner --no-privileges \
  --role=kivora_migrate --exit-on-error < "$BACKUP_DIR/kivora.dump"
docker compose build migrate
docker compose run --rm --no-deps migrate alembic upgrade head
docker compose run --rm --no-deps migrate alembic check
docker compose up -d --wait api worker outbox
```

4. Сверьте пользователей, пространства, проекты, привязки и историю. Миграция `adb416c9c41d` сбрасывает незавершённые переходы OAuth и десятиминутные каталоги выбора. Пользователи могут начать подключение заново. Если требуется возврат, остановите новый проект и используйте прежнюю копию до допуска записи. При наличии строк в `user_credentials` откат миграции блокируется во избежание потери данных.

## Диагностика

| Симптом | Что проверить |
| --- | --- |
| OpenBao закрыт, недоступен или ещё не инициализирован | Состояние через `bao status`, том, DNS и TLS. Сначала восстановите доступ к OpenBao |
| API или воркер не запускаются | Наличие файлов AppRole, UID и права, срок SecretID, пароль конкретной роли в БД и KV. После исправления повторите `up` |
| `503 secret_unavailable` | Права на точный KV-путь, токен, версию ключа, контекст и доступность Transit. После ошибки callback начните OAuth заново |
| После ротации не читается старая запись | Проверьте версию шифротекста и сохранность прежних ключей. Не переписывайте повреждённую строку пустым значением |
| Воркер вернул `secret_unavailable` | Временная недоступность допускает повторы в пределах очереди. Исправьте отказ в доступе или конфигурацию, затем повторите синхронизацию |

Не включайте сбор локальных переменных исключений, тел HTTP, заголовков авторизации или параметров SQL в APM. Ограничьте доступ к аудиту OpenBao и включите ротацию журналов. Для диагностики достаточно кода ошибки, роли, версии ключа, времени и идентификатора операции.
