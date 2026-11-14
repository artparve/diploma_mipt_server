# Информационная страница проекта МФТИ

Приложение на стандартной библиотеке Python. Для локального запуска:

```sh
python3 app.py
```

Откройте http://127.0.0.1:8000. Изменения в ветке `main` публикуются через GitHub Actions. Для работы нужны секреты репозитория `DEPLOY_KEY` (приватный ключ деплоя) и `HOST_KEY` (проверенный SSH host key сервера). В окружении `prod` можно задать переменную `DEPLOY_HOST`; по умолчанию используется `185.182.108.53`.

## Резервные копии

[Выгрузка PostgreSQL и доставка копий на Windows через Syncthing](docs/postgresql-backup-syncthing.md).

## Локальный сервер приёма данных CCRQS

Из корня репозитория в PowerShell:

```powershell
docker compose up --build --wait
Invoke-RestMethod http://127.0.0.1:8001/health
```

API доступен на `http://127.0.0.1:8001`, OpenAPI UI — на `/docs`. При старте API применяет миграции Alembic. PostgreSQL доступен внутри сети Compose. `docker compose down` останавливает сервисы с сохранением тома БД. Порт API задаётся `CCRQS_PORT`, локальный ключ — `CCRQS_IMPORT_TOKEN`, пространство внешних ID — `CCRQS_PRODUCER_ID`. Значения из Compose предназначены для локального запуска.

Сборка пакета из сохранённого прогона v8, где `$pipeline` — путь к каталогу с `pipeline.py`, а `$run` — путь к `runs/<run_id>` в этом каталоге:

```powershell
New-Item -ItemType Directory -Force .local
python tools/build_import.py $pipeline $run .local/import.json
curl.exe --fail-with-body -H 'Authorization: Bearer local-ccrqs-import' -H 'Content-Type: application/json' --data-binary '@.local/import.json' http://127.0.0.1:8001/api/v1/import
```

[Контракт импорта и проверка в Docker](docs/import-v1.md).
