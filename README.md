# Kivora

Kivora собирает историю разработки из GitHub и даёт участникам рабочего пространства доступ к изменениям в выбранных репозиториях. Владелец решает, какие репозитории и с кем разделить.

Kivora Self-hosted можно запустить на своём сервере бесплатно. PostgreSQL хранит данные и историю запусков. [RabbitMQ](docs/rabbitmq.md) доставляет задания, [Redis](docs/redis.md) ограничивает запросы и кеширует статусы, [OpenBao](docs/openbao.md) управляет секретами. Для работы с GitHub понадобится собственный GitHub App.

## Запуск

Для backend нужны Docker с Compose v2, Python 3.14 и uv. Для интерфейса нужны Node.js 22.13+ или 24+ и npm. Выполняйте команды из корня репозитория.

### Backend в Docker Compose

Ниже приведён первый запуск на машине разработчика. Для существующей БД сначала прочитайте [порядок перехода](docs/migrations.md). Для сервера используйте [конфигурацию с TLS](docs/openbao.md#production).

```sh
uv sync --locked
cp -n .env.example .env
export KIVORA_UID=$(id -u) KIVORA_GID=$(id -g)
export COMPOSE_FILE=compose.yaml:compose.operator.yaml
docker compose up -d openbao
```

При первом запуске OpenBao закрыт. Выполните [инициализацию и unseal](docs/openbao.md#инициализация-и-unseal), затем настройте доступ. Команда `setup` запросит токен оператора в терминале. Сохраните выведенные accessor для последующего отзыва SecretID.

```sh
uv run --locked python ops/openbao/admin.py setup
docker compose up -d --build --wait api worker outbox
docker compose ps -a
curl -fsS http://localhost:8000/health
```

Одноразовые сервисы `rabbitmq-init` и `redis-init` создают файлы доступа серверов, `migrate` обновляет схему. Для всех трёх нормален выход с кодом 0. [Swagger UI](http://localhost:8000/docs) доступен после старта API. Регистрация, рабочие пространства и проекты работают без GitHub App.

Сохраняйте тот же набор Compose-файлов и UID/GID при следующих запусках. `compose.operator.yaml` открывает OpenBao только на `127.0.0.1` для локального администрирования. Базовый Compose не публикует порт. После `docker compose down` тома `pgdata`, `bao-data`, `rabbitmq-data` и конфигурации серверов сохраняются. При перезапуске сначала поднимите `openbao`, выполните unseal и запустите остальные сервисы. Повторять init и setup не нужно.

### API, publisher и воркер через uv

После настройки OpenBao добавьте `compose.local.yaml`, чтобы открыть PostgreSQL, RabbitMQ и Redis на loopback. При нестандартных портах задайте `DB_PORT`, `RABBITMQ_PORT`, `REDIS_PORT` и `OPENBAO_URL` для процессов на хосте.

```sh
export COMPOSE_FILE=compose.yaml:compose.operator.yaml:compose.local.yaml
docker compose build migrate
docker compose up -d --build --wait db redis rabbitmq
uv run --locked alembic upgrade head
uv run --locked uvicorn kivora.api:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

Во втором терминале запустите издатель. Порт проверки готовности отличается от порта worker на том же хосте.

```sh
PROBE_PORT=9001 uv run --locked python -m kivora.outbox
```

В третьем терминале из того же каталога запустите воркер.

```sh
uv run --locked python -m kivora.worker
```

Процессы ищут свою пару AppRole в `secrets/openbao/<роль>/`. `GET /health/live` проверяет процесс, `GET /health/ready` и совместимый `GET /health` проверяют доступ API к PostgreSQL, Redis и OpenBao. Подробнее о [проверках и метриках](docs/architecture.md#готовность-и-метрики). Для проверки схемы используйте `uv run --locked alembic check`.

### Веб-интерфейс

После запуска API любым из способов выше выполните в отдельном терминале из корня проекта следующие команды.

```sh
cd frontend
npm ci
npm run dev
```

Откройте [Kivora](http://localhost:5173). Vite слушает порт 5173 и проксирует относительные запросы `/auth` и `/workspaces` со всеми подпутями в `http://127.0.0.1:8000`. Для другого порта API задайте, например, `KIVORA_API=http://127.0.0.1:8080 npm run dev`. Это настройка процесса Vite. Секреты и корневой `.env` во frontend передавать не нужно. Используйте один и тот же хост в браузере и `PUBLIC_URL`, поскольку cookie не переносится между `localhost` и `127.0.0.1`.

Интерфейс написан на React и TypeScript. Маршруты находятся в [main.tsx](frontend/src/main.tsx), клиент TanStack Query в [api.ts](frontend/src/api.ts), типы ответов в [types.ts](frontend/src/types.ts). Первая тема зависит от системы, выбор сохраняется в `localStorage`. Токен сессии доступен только браузеру через HttpOnly cookie.

### Возврат из GitHub

Чтобы после авторизации вернуться к выбору репозиториев, задайте в **корневом** `.env` адрес интерфейса. В новом `.env.example` он уже указан.

```dotenv
PUBLIC_URL=http://localhost:8000
FRONTEND_URL=http://localhost:5173
```

После изменения настроек пересоздайте API с теми же Compose-файлами. Setup URL и Callback URL в GitHub по-прежнему ведут на **API**. Используйте только доверенный адрес в `FRONTEND_URL`.

При заданном `FRONTEND_URL` сервер после обработки браузерного запроса с `Accept: text/html` перенаправляет на `/github/return?status=…` в интерфейсе. Это касается результата callback и ошибок setup. Успешный setup по-прежнему отправляет пользователя на авторизацию GitHub. Проверки сессии, одноразового state, PKCE и роли владельца сохранены. В адрес интерфейса попадает только HTTP-статус. В той же вкладке Kivora восстанавливает путь к проекту из `sessionStorage` и запрашивает каталог через `GET /workspaces/{workspace_id}/github/available`.

При пустом `FRONTEND_URL` или запросе JSON остаётся исходный ответ API. Если видите JSON, вернитесь в проект в том же браузере и откройте **Репозитории → Подключить репозиторий → Обновить каталог**. Каталог доступен 10 минут. Повторная авторизация заменит его.

### Проверка интерфейса

1. Зарегистрируйтесь с email и паролем из 12–256 символов. Обновите страницу и проверьте сессию. Переключите тему, выйдите через меню аккаунта и войдите снова.
2. Создайте пространство и проект. В другом профиле браузера зарегистрируйте второго пользователя и скопируйте его UUID в меню аккаунта. Добавьте его на вкладке «Участники». Проверьте чтение проекта без кнопок управления и удаление участника владельцем.
3. В проекте выберите «Подключить репозиторий». Без настройки GitHub App появится сообщение о недоступности интеграции. С настроенным приложением проверьте «Новая установка» и «Уже установлено». Выберите аккаунт и до 100 репозиториев за раз. Каталог не сообщает приватность, поэтому интерфейс запрашивает подтверждение общего доступа при каждой привязке.
4. На вкладке «Репозитории» откройте «Задания». При работающем воркере дождитесь завершения, проверьте время полного прохода и запустите синхронизацию вручную. Активные задания опрашиваются каждые 4 секунды, пока открыта вкладка репозиториев. Проверьте «Просмотр файла» для активной привязки и «Посмотреть diff» у PR в истории. При HTTP 429 дождитесь окончания обратного отсчёта.
5. Проверьте общую «Историю», фильтрацию и переключение страниц. Даты включают оба дня в часовом поясе браузера. Верхняя граница API — начало следующего местного дня. Незавершённые синхронизации отмечаются предупреждением.

Для автоматических проверок и локального просмотра сборки выполните в `frontend/` следующие команды. Остановите dev-сервер перед запуском preview, оба используют один порт.

```sh
npm test
npm run typecheck
npm run build
npm run preview
```

Сборка создаётся в `frontend/dist/`. Для размещения за reverse proxy отдавайте статику с fallback на `index.html` для маршрутов React Router. Направляйте `/auth`, `/workspaces`, `/github/setup`, `/github/callback` и `/github/webhook` в FastAPI. Путь `/github/return` принадлежит интерфейсу. Используйте HTTPS и один origin для интерфейса и API. Для разработки Vite и FastAPI работают на разных портах, запросы JavaScript проходят через proxy.

## Устройство приложения

Kivora устроена как [модульный монолит](docs/architecture.md). API, издатель и воркер используют один пакет `src/kivora`, одну схему БД и запускаются разными процессами.

| Модуль | Ответственность |
| --- | --- |
| `api.py`, `config.py`, `db.py`, `models.py` | FastAPI, настройки, сессии SQLAlchemy и таблицы |
| `secret_provider.py`, `infrastructure/openbao.py` | AppRole, чтение KV v2 и операции Transit |
| `credentials.py`, `rewrap.py` | Пользовательские секреты и переход на новую версию ключа |
| `auth.py`, `access.py` | Пароли, сессии, проверка членства и принадлежности проекта |
| `workspaces.py` | Пространства, участники и внутренние проекты |
| `github/connect.py`, `repositories.py` | Авторизация GitHub App, временный список доступных репозиториев и выбор для проекта |
| `github/client.py`, `github/content.py`, `github/webhooks.py` | HTTPX, токены, пагинация, файлы, diff, связи с issues и приём событий |
| `sync/api.py`, `sync/queue.py`, `sync/service.py`, `worker.py` | Статусы, аренда, нормализация и обработка заданий |
| `events.py`, `outbox.py`, `infrastructure/rabbitmq.py` | События, подтверждение публикации, ACK и DLQ |
| `limits.py`, `infrastructure/redis.py`, `sync/history.py` | Распределённые лимиты, пул Redis и кеш запусков |
| `history.py`, `context.py` | REST для истории и внутренний сервис чтения для будущего AI |

Доступ к БД выполняют явные асинхронные запросы SQLAlchemy. При появлении второго провайдера его клиент и преобразование данных можно вынести в соседний модуль. Сейчас таблицы установок и загрузка данных рассчитаны на GitHub.

Для ASGI используется Uvicorn, для PostgreSQL — asyncpg и SQLAlchemy с поддержкой asyncio. `pydantic[email]` проверяет синтаксис email. `argon2-cffi` реализует Argon2id и генерирует соль. Пароли длиной 12–256 символов хешируются в отдельных потоках, одновременно не более четырёх операций на процесс. `PyJWT[crypto]` подписывает JWT приложения алгоритмом RS256. Для тестов ключи генерируются во временном каталоге. `uv_build` собирает пакет из `src/`.

## Конфигурация

В `.env` указывают только несекретные настройки. Локально значения переменных процесса имеют приоритет. Compose передаёт контейнерам явный список параметров. Пароли БД, ключи и секреты GitHub поступают из [KV v2](docs/openbao.md#секреты-интеграций).

| Переменная | Назначение |
| --- | --- |
| `DEPLOYMENT_MODE` | `self-hosted` или `cloud`. Для Cloud нужен TLS к OpenBao, RabbitMQ и Redis |
| `PUBLIC_URL`, `FRONTEND_URL` | Внешние адреса API и интерфейса. Для HTTPS cookie получает флаг Secure |
| `SESSION_HOURS` | Срок сессии в часах |
| `WORKER_CONCURRENCY`, `WORKER_PREFETCH` | Параллельные проходы и число неподтверждённых сообщений на процесс |
| `OUTBOX_POLL_SECONDS` | Интервал проверки пустого outbox |
| `RABBITMQ_TIMEOUT`, `RABBITMQ_HEARTBEAT` | Таймаут AMQP и heartbeat в секундах |
| `REDIS_CONNECTIONS`, `REDIS_TIMEOUT` | Размер пула и таймаут операции |
| `RATE_LIMITS` | JSON с [ёмкостями и периодом пополнения](docs/redis.md#распределённые-лимиты) |
| `FORWARDED_ALLOW_IPS` | Доверенные адреса reverse proxy для Uvicorn в Compose, по умолчанию пусто |
| `GITHUB_APP_ID`, `GITHUB_APP_SLUG`, `GITHUB_CLIENT_ID` | Публичные идентификаторы GitHub App |
| `GITHUB_API_VERSION` | Версия REST API GitHub |
| `OPENBAO_TIMEOUT`, `OPENBAO_RETRIES` | Таймаут HTTPX в секундах и число повторов после первой попытки |
| `API_PORT`, `DB_PORT`, `OPENBAO_PORT` | Порты хоста при соответствующей публикации. Внутри сети используются 8000, 5432 и 8200 |
| `KIVORA_UID`, `KIVORA_GID` | UID и GID процессов Python в Compose, по умолчанию 10001. Владелец файлов AppRole должен совпадать с UID процесса |
| `IDENTITIES_DIR`, `TLS_DIR` | Каталоги AppRole и TLS на хосте для Compose. В контейнер монтируются только нужные ему файлы |
| `OPENBAO_URL`, `OPENBAO_CA`, `OPENBAO_IDENTITY_DIR` | Адрес, путь к CA и каталог конкретной роли для запуска Python вне Compose |
| `DB_HOST`, `DB_PORT`, `DB_NAME` | При запуске через uv по умолчанию `127.0.0.1`, `5432`, `kivora` |

На reverse proxy отключите запись query string, Cookie, Authorization и тела запроса. В URL обратного вызова есть одноразовый `code`.

## API и модель доступа

`POST /auth/register` создаёт пользователя и сразу открывает сессию. `POST /auth/login` открывает новую сессию, `GET /auth/me` возвращает UUID и email, `POST /auth/logout` отзывает текущую сессию. В cookie `kivora_session` лежит случайный токен из 32 байт с `HttpOnly` и `SameSite=Lax`. В PostgreSQL хранится только SHA-256 токена. По истечении срока доступ прекращается сразу, воркер удаляет старые записи раз в пять минут.

Для всех `POST` и `DELETE` пользовательского API нужен заголовок `X-Kivora: 1`, включая регистрацию и вход. В Swagger UI заполните поле `x-kivora` числом `1`. Это защита от межсайтовых запросов при отключённом CORS. Исключение — webhook с проверкой HMAC. Веб-клиент отправляет этот заголовок через same-origin proxy.

| Возможность | owner | member |
| --- | --- | --- |
| Читать пространство, участников, проекты, подключённые репозитории, файлы, diff, историю и статусы | да | да |
| Создавать проекты, добавлять и удалять участников | да | нет |
| Подключать GitHub App, видеть каталог GitHub и выбирать репозитории | да | нет |
| Запускать ручную синхронизацию | да | нет |

Создатель пространства получает `owner`. Через `POST /workspaces/{workspace_id}/members` можно добавить зарегистрированного пользователя по его UUID из `GET /auth/me` с ролью `member`. Подтверждения владения почтой пока нет. `DELETE /workspaces/{workspace_id}/members/{user_id}` удаляет участника. Назначение второго владельца и передача владения пока не реализованы.

**При выборе приватного репозитория вы открываете его данные всем участникам пространства.** Членство Kivora определяет доступ внутри продукта. Индивидуальные права каждого участника на GitHub при чтении локальной истории не проверяются. Для разных групп доступа создавайте разные пространства. Чужой ресурс возвращает `404`, недостаточная роль внутри своего пространства — `403`, истёкшая сессия — `401`.

### Пример локальной работы

```sh
api=http://localhost:8000
jar=$(mktemp)
curl -sS -c "$jar" -H 'X-Kivora: 1' -H 'Content-Type: application/json' \
  -d '{"email":"dev@example.com","password":"local-demo-only-123"}' "$api/auth/register"
curl -sS -b "$jar" "$api/auth/me"
curl -sS -b "$jar" -H 'X-Kivora: 1' -H 'Content-Type: application/json' \
  -d '{"name":"Команда"}' "$api/workspaces"
ws=UUID_ИЗ_ОТВЕТА
curl -sS -b "$jar" -H 'X-Kivora: 1' -H 'Content-Type: application/json' \
  -d '{"name":"Backend"}' "$api/workspaces/$ws/projects"
project=UUID_ПРОЕКТА
curl -sS -b "$jar" "$api/workspaces/$ws/projects/$project/changes"
curl -sS -b "$jar" -X POST -H 'X-Kivora: 1' "$api/auth/logout"
```

Вместо `UUID_ИЗ_ОТВЕТА` и `UUID_ПРОЕКТА` подставьте поле `id` соответствующего ответа. Удалите временный файл cookie после работы. Для подключения GitHub выполните вход в браузере по инструкции ниже.

## Регистрация GitHub App

В GitHub откройте Settings → Developer settings → GitHub Apps → New GitHub App. Используйте [инструкцию регистрации](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app). Для установки в других организациях выберите подходящую видимость приложения. Установка в организации может потребовать одобрения её администратора.

1. Укажите Homepage URL. Для примеров ниже `PUBLIC_URL` равен `http://localhost:8000`. Используйте один и тот же хост в браузере и настройках, включая выбор между `localhost` и `127.0.0.1`.
2. Установите **Setup URL** в `http://localhost:8000/github/setup` и **Callback URL** в `http://localhost:8000/github/callback`. Замените базовую часть обоих адресов на `PUBLIC_URL` своего стенда. Оставьте **Request user authorization (OAuth) during installation** и **Redirect on update** выключенными. Kivora сама начинает отдельный OAuth-переход с PKCE после установки.
3. Для первой загрузки можно отключить **Active** в разделе Webhook. Для событий нужен публично доступный HTTPS-адрес `https://<ваш-хост>/github/webhook` и отдельный секрет высокой энтропии, одинаковый в настройках GitHub и в KV по пути `github/webhook`. Localhost напрямую GitHub недоступен. Используйте JSON и проверку TLS. Подпишитесь на **Push**, **Pull request**, **Issues**, **Release**. События установки и изменения списка репозиториев приложение получает автоматически.
4. Задайте только перечисленные ниже права **Repository permissions**. При установке выберите **Only select repositories** и разрешите только нужные репозитории. Права записи, разрешения организации и аккаунта для этой версии не нужны.
5. Скопируйте App ID, slug, Client ID в `.env`, сгенерируйте Client secret и приватный ключ. Загрузите их [в OpenBao](docs/openbao.md#секреты-интеграций). После изменения публичных идентификаторов пересоздайте API и воркер.

| Разрешение | Уровень | Для чего нужно |
| --- | --- | --- |
| Metadata | Read-only, автоматически | Идентификация и список репозиториев |
| Contents | Read-only | [Коммиты](https://docs.github.com/en/rest/commits/commits), [релизы](https://docs.github.com/en/rest/releases/releases), Git trees и blobs, события push |
| Pull requests | Read-only | [PR и изменённые файлы](https://docs.github.com/en/rest/pulls/pulls) |
| Issues | Read-only | [Список issues](https://docs.github.com/en/rest/issues/issues) и доступные связи |

Права можно сверить с [таблицей GitHub Apps](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps).

### Проверка подключения в одном браузере

Выполните шаги в `<PUBLIC_URL>/docs`. Cookie браузера и cookie из curl принадлежат разным сессиям. Открывайте полученную ссылку в том же браузере, в котором начинали подключение.

1. Вызовите `POST /auth/login` с email и паролем Kivora. Выберите пространство и проект через `GET /workspaces` и `GET /workspaces/{workspace_id}/projects`. Для каждого пользовательского POST указывайте `x-kivora = 1`.
2. Вызовите `POST /workspaces/{workspace_id}/github/connect` и перейдите по `url` из ответа. Для новой установки выберите личный аккаунт или организацию в GitHub. Если приложение уже установлено, используйте `?existing=true` для всех доступных установок либо `?installation_id=77` для одной. После одобрения установки администратором также используйте режим существующей установки.
3. Подтвердите авторизацию GitHub. Когда `FRONTEND_URL` пустой, callback вернёт JSON с аккаунтами, `installation_id`, временем истечения и репозиториями. При настроенном возврате откроется веб-интерфейс. В обоих случаях каталог в течение 10 минут доступен через `GET /workspaces/{workspace_id}/github/available`. Новый успешный callback заменит каталог этой сессии в выбранном пространстве.
4. Передайте **числовые GitHub ID** из каталога в `POST /workspaces/{workspace_id}/projects/{project_id}/repositories`. Один запрос привязывает до 100 репозиториев одной установки. Повторите для других аккаунтов. После привязки `GET /workspaces/{workspace_id}/github/installations` показывает сохранённые установки. Пример тела запроса с условными ID приведён ниже.

```json
{
  "installation_id": 77,
  "repository_ids": [101, 102]
}
```

В ответе у каждого репозитория есть `id` (UUID Kivora для дальнейших запросов) и `external_id` (числовой ID GitHub). Привязка сразу ставит задание в очередь. Для следующих примеров обозначим `P = /workspaces/{workspace_id}/projects/{project_id}` и `R = P/repositories/{repository_id}`.

| Запрос | Результат |
| --- | --- |
| `GET P/repositories` | Репозитории, флаг активности и время последнего полного прохода |
| `POST R/syncs` | Ручной запуск, HTTP 202 и идентификатор задания. Допустим `Idempotency-Key` с UUID |
| `GET R/file?path=README.md&ref=main` | Файл из разрешённого дерева, `ref` необязателен |
| `GET R/pulls/{number}/diff` | Патчи с признаком полноты |
| `GET R/syncs?limit=25&offset=0` | Запуски от новых к старым |
| `GET R/syncs/{job_id}` | Состояние, попытки, время и безопасный код ошибки |
| `GET P/changes?kind=pull&since=2026-01-01T00:00:00Z&until=2026-02-01T00:00:00Z` | PR, созданные в январе по UTC |

Для `changes` доступны `repository_id`, `kind` (`pull`, `issue`, `commit`, `release`), `since`, `until`, `offset` и `limit` до 100. Границы интервала — `[since, until)`, обязательна временная зона. У PR и issues фильтрация идёт по созданию, у коммитов — по дате коммитера с резервной датой автора, у релизов — по публикации с резервной датой создания. `has_more` говорит о следующей странице, `incomplete_repositories` содержит UUID репозиториев без последнего успешного прохода или с незавершённым обновлением.

### Как проверяется доступ

- [Ссылка установки](https://docs.github.com/en/apps/sharing-github-apps/sharing-your-github-app) содержит одноразовый `state`. Сервер хранит его хеш, привязку к сессии и пространству. На [Setup URL](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/about-the-setup-url) параметр `installation_id` считается неподтверждённым.
- Для [пользовательской авторизации](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app) создаются новый `state` и PKCE S256. Каждый переход действует 10 минут. Проверяются та же сессия и роль владельца. Одноразовый код обменивается на пользовательский токен только на сервере.
- Kivora сверяет App ID, отсутствие приостановки и установку через `GET /user/installations`, затем получает доступное пересечение через [`GET /user/installations/{id}/repositories`](https://docs.github.com/en/rest/apps/installations). Transit шифрует PKCE verifier и пользовательский access token. Токен привязан к пространству, сессии и установке. Он пригоден для выбора репозиториев в течение 10 минут и удаляется вместе с каталогом. Refresh token не сохраняется.
- При выборе Kivora сверяет ID с каталогом, повторно проверяет доступ пользователя через GitHub и проверяет права установки через `GET /installation/repositories`. Для получения [installation access token](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) сервер подписывает короткоживущий JWT и вызывает [`POST /app/installations/{id}/access_tokens`](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app) с явным списком `repository_ids` и правами чтения. При синхронизации и чтении кода токен ограничен одним репозиторием. Installation token остаётся в памяти процесса.
- Установка может использоваться в нескольких пространствах после независимой авторизации в каждом из них. Составные внешние ключи запрещают связать проект и установку из разных пространств. Данные разных привязок хранятся отдельно.

## Синхронизация

Привязка, первоначальное задание и событие в [transactional outbox](docs/rabbitmq.md#transactional-outbox) создаются в одной транзакции. Воркер последовательно получает PR и issues во всех состояниях, историю коммитов основной ветки и релизы. PR из списка issues отфильтровываются. Следующая страница берётся из [`Link` с `rel="next"`](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api). Клиент отклоняет циклы и переходы на чужой хост. Лимит одного обычного ответа — 32 МиБ.

- Издатель выбирает данные из `outbox` через `FOR UPDATE SKIP LOCKED`. RabbitMQ передаёт сообщение воркеру, который проверяет конкретное задание в `sync_jobs` и завершает транзакцию захвата до HTTP-запросов. На репозиторий приходится не более одной активной задачи. Повторный запуск во время обработки выставляет `rerun`, после успешного прохода выполняется один дополнительный.
- Состояния — `queued`, `running`, `retrying`, `succeeded`, `failed`. До четырёх попыток на запуск. Сетевые ошибки и 5xx приводят к паузам 5, 10 и 20 секунд. При [лимитах GitHub](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) учитываются `Retry-After` и `X-RateLimit-Reset`, при отсутствии указаний ожидание начинается с минуты. Обычный отказ в правах завершает запуск.
- Аренда задания длится три минуты и продлевается при записи страниц. После сбоя другой воркер получает новый UUID аренды. Каждая запись и смена статуса требуют актуальной аренды. Старый процесс теряет право записи.
- Сохранение каждой страницы выполняется через `ON CONFLICT` по репозиторию, типу объекта и внешнему ID. Для коммита используется SHA. Только полностью завершённый обход удаляет записи, отсутствующие в новом наборе. Во время синхронизации или после сбоя возможна смесь старых и новых данных. Учитывайте `incomplete_repositories`.
- `POST /github/webhook` проверяет [HMAC-SHA256 исходных байтов](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries). Уникальный [`X-GitHub-Delivery`](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks) фиксируется в той же транзакции, что и постановка задания. Содержимое webhook не сохраняется. Проверка подписи предшествует разбору JSON.
- События `push`, `pull_request`, `issues` и `release` обновляют только выбранные репозитории. При `installation.deleted`, `installation.suspend` и `installation_repositories.removed` соответствующие привязки отключаются, задания останавливаются, временные каталоги этой установки удаляются. Для восстановления нужен новый выбор. Кэш отключённых репозиториев остаётся в БД, интерфейсы чтения истории и кода его исключают.


## Граница для будущего AI

Точка входа — [`ProjectContext`](src/kivora/context.py). Создавайте её в доверенном коде на один запрос. `session` в примере — проверенная серверная сессия из зависимости `kivora.auth.Session`. Не берите `user_id` из тела запроса или аргументов модели. Передавайте модулю только необходимые результаты чтения, без подключения к БД, токенов, HTTP-клиента и настроек.

```python
from kivora.context import ProjectContext

context = ProjectContext(
    sessions=request.app.state.sessions,
    github=request.app.state.github,
    user_id=session.user_id,
    workspace_id=workspace_id,
    project_id=project_id,
)

info = await context.project()
pulls = await context.changes(kind="pull", since=start, until=end)
commits = await context.changes(kind="commit", since=start, until=end)
releases = await context.changes(kind="release", since=start, until=end)
diff = await context.diff(repository_id, number=42)
file = await context.file(repository_id, "src/main.py", ref="main")
issues = await context.related_issues(repository_id, number=42)
```

Указывайте `repository_id` из `info.repositories`. Даты `start` и `end` должны содержать временную зону. При каждом вызове заново проверяются членство и проект. Методы с доступом к GitHub проверяют активную привязку и повторно проверяют доступ перед выдачей загруженных данных. Ошибки локального доступа возвращаются как `HTTPException`. HTTP-маршруты чтения файлов и diff используют тот же контекст. Связи с issues доступны внутри backend.

Для данных по запросу возвращается `Source` с полями `status`, `url`, `data`, `reason`. Учитывайте состояния `ok`, `partial` и `unavailable`. Не интерпретируйте недоступные или неполные данные как отсутствие изменений. Ссылки на объекты истории лежат в `Record.url`.

- `file` разрешает путь внутри конкретного репозитория. Сначала определяется коммит по ветке или SHA, затем читаются отдельные [Git trees](https://docs.github.com/en/rest/git/trees) и [blob](https://docs.github.com/en/rest/git/blobs). Поддерживаются обычные файлы UTF-8 до 1 МиБ, до 20 компонентов пути. Переходы `..`, симлинки, подмодули, типичные файлы секретов и LFS-указатели запрещены. Список имён не гарантирует отсутствия секретов в коде.
- `diff` возвращает патчи по файлам PR с именами, статусом, количеством добавленных и удалённых строк. Ограничение Kivora — 2 МиБ текста патчей. [GitHub возвращает до 3000 файлов](https://docs.github.com/en/rest/pulls/pulls#list-pull-requests-files). Отсутствие патча, расхождение счётчиков, изменение ревизии в ходе чтения и превышение объёма дают `partial`. Патчи запрещённых путей скрыты. Все формы усечения у источника выявить невозможно.
- `related_issues` использует [GraphQL PullRequest.closingIssuesReferences](https://docs.github.com/en/graphql/reference/pulls#pullrequest) и возвращает до 100 доступных связанных issues того же репозитория. Межрепозиторные ссылки исключаются. Поиск по упоминаниям в тексте не выполняется.

Тексты GitHub являются недоверенными пользовательскими данными. Перед передачей данных внешнему провайдеру понадобятся собственная политика раскрытия и фильтрация. Backend не клонирует репозитории и не сохраняет запрошенные файлы или патчи.

## Тесты и хуки

Для тестов нужна выделенная PostgreSQL. Профиль `test` поднимает временную БД в памяти на порту 55432. Каждый тест с БД создаёт случайную схему, применяет реальные миграции Alembic и удаляет свою схему после выполнения. Ответы GitHub подставляются через `httpx.MockTransport`, ключи действующего приложения не нужны.

```sh
uv sync --locked
mkdir -p secrets
test -e secrets/test-password || (umask 077 && openssl rand -hex 32 > secrets/test-password)
docker compose --profile test up -d --wait test-db
KIVORA_TEST_OPENBAO=1 KIVORA_TEST_MESSAGING=1 uv run --locked pytest -q
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src
uv run --locked pre-commit install --hook-type pre-commit --hook-type pre-push
uv run --locked pre-commit run --all-files
uv run --locked pre-commit run --hook-stage pre-push --all-files
```

С `KIVORA_TEST_OPENBAO=1` pytest запускает отдельный контейнер OpenBao со случайным портом на loopback, проверяет AppRole, KV, Transit, ротацию, восстановление Raft и удаляет тестовый том. Флаг `KIVORA_TEST_MESSAGING=1` отдельно включает временный Compose-проект с реальными PostgreSQL, RabbitMQ, Redis, OpenBao, API, двумя worker и двумя publisher. Тест проверяет перезапуск брокера и процессов, доставку, DLQ, ACL, TTL, ошибки зависимостей и восстановление. Без соответствующих флагов Docker-наборы пропускаются. Для собственного тестового PostgreSQL можно передать `TEST_DATABASE_URL` только процессу pytest. База должна иметь суффикс `_test`, а роль — право создавать схемы.

Хуки проверяют пробелы, конец файлов, YAML, TOML, JSON, маркеры конфликтов, крупные файлы, ключи, отладочные выражения, Ruff и mypy. Перед push также запускается pytest. Во время push тестовая БД должна быть доступна. До первого добавления файлов в Git команда `--all-files` может пропустить их. Для проверки и новых файлов используйте `git ls-files -co --exclude-standard -z | xargs -0 uv run --locked pre-commit run --files`.
