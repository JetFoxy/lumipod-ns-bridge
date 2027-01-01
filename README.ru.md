# lumipod-ns-bridge

[English](README.md) | Русский

Приватный автономный сервис, который забирает показания глюкозы, историю доставки инсулина помпой и события приложения из облака Lumipod и дедуплицированно пересылает их на сайт Nightscout в виде entries, treatments и devicestatus. Облако вендора только читается (записей нет), учётные данные обмениваются напрямую между API вендора и вашим Nightscout; это не форк и не компонент какого-либо приложения, данные не проходят через третью сторону.

## Быстрый старт

Требуется Python 3.11 или новее.

```sh
cd /path/to/lumipod-ns-bridge
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e ".[dev]"
cp config.example.toml config.toml
$EDITOR config.toml
```

Заполните четыре поля с учётными данными, заменив плейсхолдеры реальными значениями (аккаунт, пароль, URL Nightscout, API-секрет). Проверьте конфигурацию и конверсию, не трогая Nightscout:

```sh
.venv/bin/python -m lumipod2ns.main --config config.toml --dry-run
```

Каждый подготовленный entry, treatment и devicestatus печатается одной JSON-строкой; ничего не отправляется, `state.json` не обновляется. Если вывод выглядит верно, выполните один реальный опрос:

```sh
.venv/bin/python -m lumipod2ns.main --config config.toml --once
```

Затем запустите долгоживущий демон (опрос каждые `poll_interval_sec` секунд, при ошибках backoff до 600 с):

```sh
.venv/bin/python -m lumipod2ns.main --config config.toml
```

Тесты (dev-зависимость `pytest`):

```sh
.venv/bin/python -m pytest -q
```

## Конфигурация

Конфиг читается из TOML-таблицы `[lumipod2ns]`: `./config.toml` подхватывается автоматически при наличии, `--config PATH` задаёт файл явно (отсутствующий файл — ошибка), а при отсутствии `config.toml` сервис работает только из переменных окружения. Любое поле можно также задать переменной окружения с префиксом `LUMIPOD2NS_` и именем в верхнем регистре — она имеет приоритет над TOML-значением (например `LUMIPOD2NS_LUMIPOD_PASSWORD`). Поле `lumipod_password` обязательно.

| Поле | Тип | По умолчанию | Описание |
| --- | --- | --- | --- |
| `lumipod_username` | string | `""` | Логин аккаунта в облаке вендора. |
| `lumipod_password` | string | `""` | Пароль аккаунта в облаке вендора (обязателен; в продакшене лучше через env-переменную). |
| `ns_url` | string | `""` | Базовый URL Nightscout, например `https://ns.example` без завершающего `/api/v1`. |
| `ns_secret` | string | `""` | API-секрет Nightscout (`api-secret`); для API v1 отправляется хэшированным, для API v3 используется как bearer-токен. |
| `poll_interval_sec` | integer | `300` | Интервал опроса в режиме демона, секунды. |
| `backfill_days` | integer | `14` | Насколько назад от момента первого запуска конвертировать и загружать историю. |
| `upload_glucose` | boolean | `true` | Отправлять ли CGM-записи (`sgv` entries) в дополнение к treatments и devicestatus. |
| `state_path` | string | `state.json` | Путь к файлу персистентного состояния; держите его на надёжном хранилище. |

Пример с переменными окружения:

```sh
LUMIPOD2NS_LUMIPOD_USERNAME='<account>' \
LUMIPOD2NS_LUMIPOD_PASSWORD='<password>' \
LUMIPOD2NS_NS_URL='https://<your-nightscout>' \
LUMIPOD2NS_NS_SECRET='<api-secret>' \
.venv/bin/python -m lumipod2ns.main
```

## systemd

Установите дерево сервиса в `/opt/lumipod-ns-bridge`, создайте там venv как в быстром старте, запишите в `/opt/lumipod-ns-bridge/config.toml` абсолютный доступный для записи путь состояния:

```toml
[lumipod2ns]
state_path = "/var/lib/lumipod-ns-bridge/state.json"
```

Директива `StateDirectory=lumipod-ns-bridge` в юните создаёт и владеет `/var/lib/lumipod-ns-bridge` для `User=lumipod`. Если предпочитаете хранить состояние внутри дерева установки — используйте умолчание `state_path = "state.json"` и один раз выполните `sudo chown -R lumipod:lumipod /opt/lumipod-ns-bridge`.

Затем:

```sh
sudo cp lumipod-ns-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lumipod-ns-bridge
journalctl -u lumipod-ns-bridge -f
```

Подгоните `User`, `Group`, `WorkingDirectory` и пути в `lumipod-ns-bridge.service` под ваш хост. Юнит задаёт `Environment=TZ=Europe/Moscow`; см. заметку о таймзоне в разделе «Проблемы».

## Docker

### Docker Compose

```sh
mkdir -p lumipod-data && sudo chown 1000:1000 lumipod-data
cp lumipod.env.example lumipod.env
$EDITOR lumipod.env
docker compose up -d --build
docker compose logs -f
```

`lumipod.env` и `lumipod-data/` не попадают в git. Контейнер работает под непривилегированным пользователем `lumipod` (uid/gid 1000), поэтому каталог на хосте, бинд-маунтящийся в `/data`, должен быть доступен на запись uid 1000 (`chown` выше). Файл состояния по умолчанию — `/data/state.json` внутри контейнера (`ENV LUMIPOD2NS_STATE_PATH=/data/state.json`), поэтому он переживает рестарты и пересоздание контейнера на подмаунченном томе. `TZ` по умолчанию `Europe/Moscow`, можно переопределить с хоста (`TZ=... docker compose up -d`).

### Обычный `docker run`

```sh
docker build -t lumipod-ns-bridge .
docker run -d --name lumipod-ns-bridge --restart unless-stopped \
  -e TZ=Europe/Moscow \
  -e LUMIPOD2NS_LUMIPOD_USERNAME='<account>' \
  -e LUMIPOD2NS_LUMIPOD_PASSWORD='<password>' \
  -e LUMIPOD2NS_NS_URL='https://<your-nightscout>' \
  -e LUMIPOD2NS_NS_SECRET='<api-secret>' \
  -v "$PWD/lumipod-data:/data" \
  lumipod-ns-bridge
```

`LUMIPOD2NS_STATE_PATH` задавать не нужно: образ уже указывает `/data/state.json`, поэтому для персистентности состояния достаточно маунта тома в `/data`. Предварительно дайте хостовому каталогу права на запись для uid 1000 (`sudo chown 1000:1000 lumipod-data`).

Либо подмаунтьте конфиг read-only и передайте `--config`:

```sh
docker run -d --name lumipod-ns-bridge --restart unless-stopped \
  -e TZ=Europe/Moscow \
  -v "$PWD/config.toml:/config/config.toml:ro" \
  -v "$PWD/lumipod-data:/data" \
  lumipod-ns-bridge python -m lumipod2ns.main --config /config/config.toml
```

Образ основан на `python:3.12-slim`, ставит базу часовых поясов `tzdata` плюс `requests` и `pycryptodome`, копирует `src/` и `pyproject.toml`, задаёт `TZ=Europe/Moscow` (резолвится благодаря `tzdata`) и `LUMIPOD2NS_STATE_PATH=/data/state.json`, создаёт `/data` под непривилегированного пользователя `lumipod` (uid 1000), переключается на него через `USER lumipod` и по умолчанию запускает демон. Держите `/data` (или каталог с `state_path`) на персистентном томе, чтобы состояние переживало рестарты.

## Проблемы

- **Истёкшая сессия вендора** — коды 800–806 вызывают один тихий ре-логин и повтор того же запроса. Если повтор тоже fails, опрос логирует ошибку, демон повторяет по расписанию backoff; при повторениях проверьте учётные данные.
- **Шифрованные ответы** — тела ответов вендора заворачиваются в RSA-конверт. Сервис расшифровывает их ключами из `src/lumipod2ns/keys.py`; сбой расшифровки обычно означает, что вендор сменил формат или ключ — зафиксируйте HTTP-статус и сообщите, а не правьте конфиг.
- **Nightscout отвечает 401** — клиент Nightscout автоопределяет схему авторизации на старте: пробует API v1 (хэшированный заголовок `api-secret`), при отказе получает v3 JWT по `ns_secret`. На 401 в процессе работы он переопределяет и повторяет один раз. Постоянный 401 означает неверные `ns_url` или `ns_secret`.
- **Резолв таймзоны в контейнерах** — заголовки запросов к вендору (`timeZone`, `dstOffset`) и разбор локального времени зависят от резолвимой IANA-таймзоны. В контейнерах и минимальных хостах без `TZ` (или без `/etc/localtime`, указывающего в `zoneinfo`) разрешение деградирует до UTC, и конверсия локального времени может быть неверной. Задайте `TZ` в окружении сервиса, например `TZ=Europe/Moscow` (уже задано в прилагаемых systemd-юните и Dockerfile).
- **Дубликаты после потери состояния** — при первом запуске с новым или отсутствующим `state_path` сервис сверяется с существующими в Nightscout идентификаторами treatments (`enteredBy=lumipod-ns-bridge`) до загрузки. История ограничена `backfill_days`.
