# CCRQS · Платформа экспертной оценки

Vue 3, FastAPI и PostgreSQL. Изменения в `main` публикуются на [mipt.artparve.ru](https://mipt.artparve.ru/) через GitHub Actions. [Как устроен деплой](deploy/README.md).

## Резервные копии

[Выгрузка PostgreSQL и доставка копий на Windows через Syncthing](docs/postgresql-backup-syncthing.md).

## Локальный запуск

Из корня репозитория в PowerShell:

```powershell
# Один раз, если в .env ещё нет CCRQS_GRAFANA_ADMIN_PASSWORD
if (!(Test-Path .env) -or !(Select-String -Path .env -Pattern '^CCRQS_GRAFANA_ADMIN_PASSWORD=' -Quiet)) {
    $grafanaPassword = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
    Add-Content -Path .env -Value @('', "CCRQS_GRAFANA_ADMIN_PASSWORD=$grafanaPassword") -Encoding utf8
    Remove-Variable grafanaPassword
}
docker compose up --build --wait
Invoke-RestMethod http://127.0.0.1:8001/health
```

Откройте `http://127.0.0.1:8001`. OpenAPI UI доступен на `/docs`. При старте API применяет миграции Alembic. PostgreSQL доступен внутри сети Compose. `docker compose down` останавливает сервисы с сохранением тома БД. Порт задаётся `CCRQS_PORT`, локальный ключ импорта — `CCRQS_IMPORT_TOKEN`, пространство внешних ID — `CCRQS_PRODUCER_ID`. Для локальной админки используются `local-admin` и `local-admin-password`; их можно задать переменными `CCRQS_ADMIN_LOGIN` и `CCRQS_ADMIN_PASSWORD` перед первым запуском на пустой БД.

В админке импортируйте синтетический структурированный ответ и опубликуйте его. Для экспертского сценария откройте другой профиль браузера, создайте учётную запись и нажмите «Начать оценивать». Форма `demo-h-v1` и анкета `demo-profile-v1` предназначены для технического запуска. Публикация поддерживает синтетические задания, оценки из них исключаются из исследования.

Сборка пакета из сохранённого прогона v8, где `$pipeline` — путь к каталогу с `pipeline.py`, а `$run` — путь к `runs/<run_id>` в этом каталоге:

```powershell
New-Item -ItemType Directory -Force .local
python tools/build_import.py $pipeline $run .local/import.json
curl.exe --fail-with-body -H 'Authorization: Bearer local-ccrqs-import' -H 'Content-Type: application/json' --data-binary '@.local/import.json' http://127.0.0.1:8001/api/v1/import
```

[Контракт импорта и проверка в Docker](docs/import-v1.md).

## Локальный мониторинг

Команда `docker compose up --build --wait` также запускает Prometheus и Grafana. Prometheus работает во внутренней сети Compose, порт на хосте отсутствует. Grafana слушает только `127.0.0.1` и требует входа.

| Сервис | Адрес | Назначение |
|---|---|---|
| Prometheus | `http://prometheus:9090` внутри Compose | Собирает метрики FastAPI и самого Prometheus каждые 15 секунд. |
| Grafana | `http://127.0.0.1:3000/d/ccrqs/ccrqs` | Показывает доступность API и PostgreSQL, число запросов и ошибок 5xx в секунду, задержку p95. |

Войдите в Grafana как `admin`, используя `CCRQS_GRAFANA_ADMIN_PASSWORD` из локального `.env`. При наличии существующего тома `grafana-data` значение переменной задаёт только начальный пароль. Чтобы сменить пароль существующего аккаунта, используйте настройки аккаунта Grafana. Анонимный вход, самостоятельная регистрация, публичные дашборды и снимки отключены. Порт Grafana можно изменить через `CCRQS_GRAFANA_PORT`. Данные сохраняются в томах `prometheus-data` и `grafana-data`.

Состояние целей Prometheus можно посмотреть из контейнера командой `docker compose exec -T prometheus wget -q -O - http://127.0.0.1:9090/api/v1/targets`.

Compose включает `/metrics` у FastAPI через `CCRQS_METRICS_ENABLED=1`. Метрика PostgreSQL отражает успешность запроса к БД из API. Чтобы увидеть трафик на графике, сделайте несколько запросов к порталу в течение двух интервалов сбора. Конфигурация рассчитана на локальный запуск. [Документация Prometheus](https://prometheus.io/docs/prometheus/latest/configuration/configuration/) · [Конфигурация Grafana из файлов](https://grafana.com/docs/grafana/latest/administration/provisioning/)
