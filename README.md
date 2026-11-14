# CCRQS · Платформа экспертной оценки

Vue 3, FastAPI и PostgreSQL. Изменения в `main` публикуются на [mipt.artparve.ru](https://mipt.artparve.ru/) через GitHub Actions. [Как устроен деплой](deploy/README.md).

## Резервные копии

[Выгрузка PostgreSQL и доставка копий на Windows через Syncthing](docs/postgresql-backup-syncthing.md).

## Локальный запуск

Из корня репозитория в PowerShell:

```powershell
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
