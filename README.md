# Kivora

Kivora собирает историю разработки из GitHub и даёт участникам рабочего пространства доступ к изменениям в выбранных репозиториях. Владелец решает, какие репозитории и с кем разделить. В первой версии нет LLM, агентов, эмбеддингов или генерации ответов.

## Запуск

Нужны Python 3.14, uv и PostgreSQL. Для запуска backend в контейнерах достаточно Docker с Compose v2. Для интерфейса нужны Node.js 22.13+ или 24+ и npm. Проект фиксирует версии в `uv.lock`. Выполняйте команды из корня репозитория.

Для первого запуска достаточно локальной конфигурации. Не перезаписывайте имеющийся `.env`.

```sh
cp -n .env.example .env
mkdir -p secrets
```

### Backend в Docker Compose

```sh
docker compose up --build -d
docker compose ps -a
docker compose logs migrate api worker
curl -fsS http://localhost:8000/health
```

Compose запускает PostgreSQL 18, ждёт готовности, выполняет `alembic upgrade head` в одноразовом контейнере `migrate`, затем запускает `api` и `worker`. Нормальное состояние `migrate` после запуска — `Exited (0)`. Откройте [Swagger UI](http://localhost:8000/docs). Для остановки используйте `docker compose down`. Данные останутся в томе `pgdata`. Порты привязаны к loopback, учётная запись БД предназначена для локальной разработки.

### API и воркер через uv

Для этого варианта оставьте в Compose только БД. Если уже используете собственный PostgreSQL, создайте отдельную базу `kivora` с правами на создание таблиц и укажите её в `DATABASE_URL`. Тогда команду запуска `db` можно пропустить.

```sh
uv python install 3.14
uv sync --locked
docker compose up -d --wait db
uv run --locked alembic upgrade head
uv run --locked uvicorn kivora.api:app --host 127.0.0.1 --port 8000 --no-access-log
```

Во втором терминале из того же каталога запустите воркер.

```sh
uv run --locked python -m kivora.worker
```

`GET /health` выполняет `SELECT 1`. Он не проверяет миграции, GitHub или состояние воркера. Для управления схемой используйте `uv run alembic current`, `uv run alembic check` и `uv run alembic revision --autogenerate -m change_name`. Всегда проверяйте автоматически созданные миграции в `migrations/versions/` перед применением.

Без GitHub App работают регистрация, сессии, рабочие пространства, членство, проекты и чтение локальной истории. Подключение без конфигурации возвращает `503 app_not_configured`.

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

После изменения настроек перезапустите API. Для уже собранного Compose используйте `docker compose up --build -d`. Setup URL и Callback URL в GitHub по-прежнему ведут на **API**. Используйте только доверенный адрес в `FRONTEND_URL`.

При заданном `FRONTEND_URL` сервер после обработки браузерного запроса с `Accept: text/html` перенаправляет на `/github/return?status=…` в интерфейсе. Это касается результата callback и ошибок setup. Успешный setup по-прежнему отправляет пользователя на авторизацию GitHub. Проверки сессии, одноразового state, PKCE и роли владельца сохранены. В адрес интерфейса попадает только HTTP-статус. В той же вкладке Kivora восстанавливает путь к проекту из `sessionStorage` и запрашивает каталог через `GET /workspaces/{workspace_id}/github/available`.

При пустом `FRONTEND_URL` или запросе JSON остаётся исходный ответ API. Если видите JSON, вернитесь в проект в том же браузере и откройте **Репозитории → Подключить репозиторий → Обновить каталог**. Каталог доступен 10 минут. Повторная авторизация заменит его.

### Проверка интерфейса

1. Зарегистрируйтесь с email и паролем из 12–256 символов. Обновите страницу и проверьте сессию. Переключите тему, выйдите через меню аккаунта и войдите снова.
2. Создайте пространство и проект. В другом профиле браузера зарегистрируйте второго пользователя и скопируйте его UUID в меню аккаунта. Добавьте его на вкладке «Участники». Проверьте чтение проекта без кнопок управления и удаление участника владельцем.
3. В проекте выберите «Подключить репозиторий». Без настройки GitHub App появится сообщение о недоступности интеграции. С настроенным приложением проверьте «Новая установка» и «Уже установлено». Выберите аккаунт и до 100 репозиториев за раз. Каталог не сообщает приватность, поэтому интерфейс запрашивает подтверждение общего доступа при каждой привязке.
4. На вкладке «Репозитории» откройте «Задания». При работающем воркере дождитесь завершения, проверьте время полного прохода и запустите синхронизацию вручную. Активные задания опрашиваются каждые 4 секунды, пока открыта вкладка репозиториев.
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

Это модульный монолит. API и воркер используют один пакет `src/kivora`, одну схему БД и запускаются разными процессами.

| Модуль | Ответственность |
| --- | --- |
| `api.py`, `config.py`, `db.py`, `models.py` | FastAPI, настройки, сессии SQLAlchemy и таблицы |
| `auth.py`, `access.py` | Пароли, сессии, проверка членства и принадлежности проекта |
| `workspaces.py` | Пространства, участники и внутренние проекты |
| `github/connect.py`, `repositories.py` | Авторизация GitHub App, временный список доступных репозиториев и выбор для проекта |
| `github/client.py`, `github/content.py`, `github/webhooks.py` | HTTPX, токены, пагинация, файлы, diff, связи с issues и приём событий |
| `sync/api.py`, `sync/queue.py`, `sync/service.py`, `worker.py` | Статусы, очередь PostgreSQL, нормализация и обработка заданий |
| `history.py`, `context.py` | REST для истории и внутренний сервис чтения для будущего AI |

Доступ к БД выполняют явные асинхронные запросы SQLAlchemy. При появлении второго провайдера его клиент и преобразование данных можно вынести в соседний модуль. Сейчас таблицы установок и загрузка данных рассчитаны на GitHub.

Для ASGI используется Uvicorn, для PostgreSQL — asyncpg и SQLAlchemy с поддержкой asyncio. `pydantic[email]` проверяет синтаксис email. `argon2-cffi` реализует Argon2id и генерирует соль. Пароли длиной 12–256 символов хешируются в отдельных потоках, одновременно не более четырёх операций на процесс. `PyJWT[crypto]` подписывает JWT приложения алгоритмом RS256. Для тестов ключи генерируются во временном каталоге. `uv_build` собирает пакет из `src/`.

## Конфигурация

Настройки читаются из окружения и `.env`. Переменные процесса имеют приоритет. Для Compose задавайте значения в `.env` и пересоздавайте контейнеры после изменения настроек.

| Переменная | Значение и назначение |
| --- | --- |
| `DATABASE_URL` | Локально `postgresql+asyncpg://kivora:kivora@localhost:5432/kivora`. Внутри Compose используется хост `db` |
| `PUBLIC_URL` | Внешний адрес API без пути, локально `http://localhost:8000`. Для HTTPS выставляется `Secure` у cookie |
| `FRONTEND_URL` | Доверенный адрес для браузерного возврата из GitHub. По умолчанию пустой, в `.env.example` указан `http://localhost:5173` |
| `SESSION_HOURS` | Срок жизни сессии, по умолчанию 24 часа |
| `WORKER_POLL_SECONDS` | Пауза при пустой очереди, по умолчанию 2 секунды |
| `GITHUB_APP_ID`, `GITHUB_APP_SLUG` | Числовой App ID и имя из `github.com/apps/<slug>` |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | Client ID и секрет OAuth этого же GitHub App |
| `GITHUB_PRIVATE_KEY_FILE` | Путь к приватному PEM-файлу, например `secrets/github-app.pem` |
| `GITHUB_WEBHOOK_SECRET` | Отдельный случайный секрет для подписи доставок |
| `GITHUB_API_VERSION` | Версия REST API, по умолчанию `2026-03-10` |
| `API_PORT`, `DB_PORT` | Только для портов хоста Compose, по умолчанию 8000 и 5432. Согласуйте с `PUBLIC_URL` и локальным `DATABASE_URL` |
| `KIVORA_UID`, `KIVORA_GID` | UID и GID процесса в Compose, по умолчанию 10001. При необходимости задайте числовые `id -u` и `id -g` владельца ключа |
| `TEST_DATABASE_URL` | Переменная окружения процесса pytest для отдельной БД с суффиксом `_test`. Значение по умолчанию ниже |

Храните `.env` и PEM вне Git. Локально ограничьте права на файлы командой `chmod 600 .env secrets/github-app.pem` после добавления ключа. Каталог `secrets/` монтируется только для чтения и не входит в образ. Для запуска без Docker можно указать абсолютный путь к ключу за пределами проекта. Не передавайте содержимое ключа в переменной окружения. Для публичного сервиса нужны менеджер секретов, HTTPS и отдельные учётные данные БД. В reverse proxy исключите из логов строки запроса, Cookie, Authorization и тела запросов. В URL обратного вызова есть одноразовый `code`.

## API и модель доступа

`POST /auth/register` создаёт пользователя и сразу открывает сессию. `POST /auth/login` открывает новую сессию, `GET /auth/me` возвращает UUID и email, `POST /auth/logout` отзывает текущую сессию. В cookie `kivora_session` лежит случайный токен из 32 байт с `HttpOnly` и `SameSite=Lax`. В PostgreSQL хранится только SHA-256 токена. По истечении срока доступ прекращается сразу, воркер удаляет старые записи раз в пять минут.

Для всех `POST` и `DELETE` пользовательского API нужен заголовок `X-Kivora: 1`, включая регистрацию и вход. В Swagger UI заполните поле `x-kivora` числом `1`. Это защита от межсайтовых запросов при отключённом CORS. Исключение — webhook с проверкой HMAC. Веб-клиент отправляет этот заголовок через same-origin proxy.

| Возможность | owner | member |
| --- | --- | --- |
| Читать пространство, участников, проекты, подключённые репозитории, историю и статусы | да | да |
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
3. Для первой загрузки можно отключить **Active** в разделе Webhook. Для событий нужен публично доступный HTTPS-адрес `https://<ваш-хост>/github/webhook` и отдельный секрет высокой энтропии, одинаковый в настройках GitHub и `GITHUB_WEBHOOK_SECRET`. Localhost напрямую GitHub недоступен. Используйте JSON и проверку TLS. Подпишитесь на **Push**, **Pull request**, **Issues**, **Release**. События установки и изменения списка репозиториев приложение получает автоматически.
4. Задайте только перечисленные ниже права **Repository permissions**. При установке выберите **Only select repositories** и разрешите только нужные репозитории. Права записи, разрешения организации и аккаунта для этой версии не нужны.
5. Скопируйте App ID, slug, Client ID в `.env`, сгенерируйте Client secret и приватный ключ. Укажите секрет и путь к ключу. Перезапустите API и воркер. При работе в Compose проверьте, что процесс контейнера может читать ключ без открытия доступа всем пользователям.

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
| `POST R/syncs` | Ручной запуск, HTTP 202 и идентификатор задания |
| `GET R/syncs?limit=25&offset=0` | Запуски от новых к старым |
| `GET R/syncs/{job_id}` | Состояние, попытки, время и безопасный код ошибки |
| `GET P/changes?kind=pull&since=2026-01-01T00:00:00Z&until=2026-02-01T00:00:00Z` | PR, созданные в январе по UTC |

Для `changes` доступны `repository_id`, `kind` (`pull`, `issue`, `commit`, `release`), `since`, `until`, `offset` и `limit` до 100. Границы интервала — `[since, until)`, обязательна временная зона. У PR и issues фильтрация идёт по созданию, у коммитов — по дате коммитера с резервной датой автора, у релизов — по публикации с резервной датой создания. `has_more` говорит о следующей странице, `incomplete_repositories` содержит UUID репозиториев без последнего успешного прохода или с незавершённым обновлением.

### Как проверяется доступ

- [Ссылка установки](https://docs.github.com/en/apps/sharing-github-apps/sharing-your-github-app) содержит одноразовый `state`. Сервер хранит его хеш, привязку к сессии и пространству. На [Setup URL](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/about-the-setup-url) параметр `installation_id` считается неподтверждённым.
- Для [пользовательской авторизации](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app) создаются новый `state` и PKCE S256. Каждый переход действует 10 минут. Проверяются та же сессия и роль владельца. Одноразовый код обменивается на пользовательский токен только на сервере.
- Kivora сверяет App ID, отсутствие приостановки и установку через `GET /user/installations`, затем получает доступное пересечение через [`GET /user/installations/{id}/repositories`](https://docs.github.com/en/rest/apps/installations). Пользовательские access и refresh tokens не сохраняются. В БД временно остаётся только каталог.
- При выборе Kivora сверяет ID с каталогом и повторно проверяет доступ через `GET /installation/repositories`. Для получения [installation access token](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) сервер подписывает короткоживущий JWT и вызывает [`POST /app/installations/{id}/access_tokens`](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app) с явным списком `repository_ids` и правами чтения. При синхронизации и чтении кода токен ограничен одним репозиторием. Токены не попадают в таблицы и ответы клиенту.
- Установка может использоваться в нескольких пространствах после независимой авторизации в каждом из них. Составные внешние ключи запрещают связать проект и установку из разных пространств. Данные разных привязок хранятся отдельно.

## Синхронизация

Привязка и первоначальное задание создаются в одной транзакции. Воркер последовательно получает PR и issues во всех состояниях, историю коммитов основной ветки и релизы. PR из списка issues отфильтровываются. Следующая страница берётся из [`Link` с `rel="next"`](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api). Клиент отклоняет циклы и переходы на чужой хост. Лимит одного обычного ответа — 32 МиБ.

- Очередь `sync_jobs` использует `FOR UPDATE SKIP LOCKED`. Транзакция выбора заканчивается до HTTP-запросов. На репозиторий приходится не более одной активной задачи. Повторный запуск во время обработки выставляет `rerun`, после успешного прохода выполняется один дополнительный.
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

Указывайте `repository_id` из `info.repositories`. Даты `start` и `end` должны содержать временную зону. При каждом вызове заново проверяются членство и проект. Методы с доступом к GitHub проверяют активную привязку и повторно проверяют доступ перед выдачей загруженных данных. Ошибки локального доступа возвращаются как `HTTPException`. Внешнего API для чтения файлов, diff и связей нет.

Для данных по запросу возвращается `Source` с полями `status`, `url`, `data`, `reason`. Учитывайте состояния `ok`, `partial` и `unavailable`. Не интерпретируйте недоступные или неполные данные как отсутствие изменений. Ссылки на объекты истории лежат в `Record.url`.

- `file` разрешает путь внутри конкретного репозитория. Сначала определяется коммит по ветке или SHA, затем читаются отдельные [Git trees](https://docs.github.com/en/rest/git/trees) и [blob](https://docs.github.com/en/rest/git/blobs). Поддерживаются обычные файлы UTF-8 до 1 МиБ, до 20 компонентов пути. Переходы `..`, симлинки, подмодули, типичные файлы секретов и LFS-указатели запрещены. Список имён не гарантирует отсутствия секретов в коде.
- `diff` возвращает патчи по файлам PR с именами, статусом, количеством добавленных и удалённых строк. Ограничение Kivora — 2 МиБ текста патчей. [GitHub возвращает до 3000 файлов](https://docs.github.com/en/rest/pulls/pulls#list-pull-requests-files). Отсутствие патча, расхождение счётчиков, изменение ревизии в ходе чтения и превышение объёма дают `partial`. Патчи запрещённых путей скрыты. Все формы усечения у источника выявить невозможно.
- `related_issues` использует [GraphQL PullRequest.closingIssuesReferences](https://docs.github.com/en/graphql/reference/pulls#pullrequest) и возвращает до 100 доступных связанных issues того же репозитория. Межрепозиторные ссылки исключаются. Поиск по упоминаниям в тексте не выполняется.

Тексты GitHub являются недоверенными пользовательскими данными. Перед передачей данных внешнему провайдеру понадобятся собственная политика раскрытия и фильтрация. Backend не клонирует репозитории и не сохраняет запрошенные файлы или патчи.

## Тесты и хуки

Для тестов нужна выделенная PostgreSQL. Профиль `test` поднимает временную БД в памяти на порту 55432. Каждый тест с БД создаёт случайную схему, применяет реальные миграции Alembic и удаляет свою схему после выполнения. Ответы GitHub подставляются через `httpx.MockTransport`, ключи действующего приложения не нужны.

```sh
uv sync --locked
docker compose --profile test up -d --wait test-db
uv run --locked pytest -q
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src
uv run --locked pre-commit install --hook-type pre-commit --hook-type pre-push
uv run --locked pre-commit run --all-files
uv run --locked pre-commit run --hook-stage pre-push --all-files
```

Для отдельного локального PostgreSQL вместо запуска `test-db` экспортируйте `TEST_DATABASE_URL` в оболочке перед pytest или push. Значение по умолчанию приведено ниже. Используйте имя базы с окончанием `_test` и роль с правом создавать схемы.

```sh
export TEST_DATABASE_URL=postgresql+asyncpg://kivora:kivora@localhost:55432/kivora_test
```

Хуки проверяют пробелы, конец файлов, YAML, TOML, JSON, маркеры конфликтов, крупные файлы, ключи, отладочные выражения, Ruff и mypy. Перед push также запускается pytest. Во время push тестовая БД должна быть доступна. До первого добавления файлов в Git команда `--all-files` может пропустить их. Для проверки и новых файлов используйте `git ls-files -co --exclude-standard -z | xargs -0 uv run --locked pre-commit run --files`.

## Ограничения и следующие шаги

1. **Реальный GitHub App.** Тесты с управляемыми ответами не подтверждают настройку конкретной установки. На тестовой установке проверьте перенаправления, доступ к выбранному приватному репозиторию, отсутствие доступа к невыбранному, первую загрузку, файл, diff, связи PR, доставку и повторную доставку события, затем удаление доступа. Проверьте личный аккаунт и организацию отдельно.
2. **Объём синхронизации.** Каждый проход полный, повтор начинается с первой страницы. У больших репозиториев возможны исчерпание лимитов и истечение часового токена до окончания прохода. Следующий шаг — контрольные точки, обновление токенов во время прохода и инкрементальная загрузка с периодической сверкой. Список страниц GitHub не является атомарным снимком. Сохраняется последнее состояние объекта без истории правок. При пропуске webhook потребуется ручная синхронизация. Удаление доступа к кэшу зависит от доставки события отзыва.
3. **GitHub Projects.** Проект Kivora группирует репозитории внутри пространства. Доски GitHub Projects V2 отложены. Для [списка проектов организации](https://docs.github.com/en/rest/projects/projects#list-projects-for-organization) требуется дополнительное разрешение организации `Projects: read`. [REST-список личных проектов](https://docs.github.com/en/rest/projects/projects#list-projects-for-user) не поддерживает GitHub App user и installation access tokens. Отдельно нужно проверить доступные сценарии GraphQL, определить права на поля и карточки и сопоставление с проектами Kivora.
4. **До публичного запуска.** Добавить подтверждение email, восстановление паролей, ограничение частоты входа и регистрации, аудит выдачи доступа, план хранения истории запусков и ID доставок, удаление кэша при отключении интеграции и наблюдение за неуспешными webhook.
