# Локальный импорт результатов CCRQS

`POST /api/v1/import` принимает UTF-8 JSON с `Content-Type: application/json` и ключом `Authorization: Bearer …`. Источник внешних ID задаётся настройкой ключа на сервере. Запрос — объект с `schema_version: "ccrqs-import-v1"` и `items` с 1–100 элементами. Максимальный размер тела — 8 МиБ.

Каждый элемент состоит из трёх объектов.

| Объект | Поля |
|---|---|
| `example` | `external_id`, `source_id`, `language` (`python`), `source_files` (`path`, `content`, `sha256` для каждого файла), `allowed_context`, необязательный `metadata` |
| `run` | `external_id`, `backend`, `synthetic`, необязательные `model_id`, `model_revision` и `metadata` |
| `review` | `external_id`, `prompt`, `raw_response`, `structured_response`, `status`, необязательные `automatic_checks` и `metadata` |

`structured_response` проверяется по `review_response_v4.schema.json`. Сырой текст хранится отдельно. При `manual_extraction_required` `structured_response` равен `null`, исходный текст обязателен. `infrastructure_error` допускает отсутствие обоих ответов. `awaiting_experts` и `measured_empty_review` требуют сырый и структурированный ответы. Во втором случае `issues` пуст. `status` описывает результат прогона. Статус публикации каждой новой записи — `pending_review`.

HTTP 200 возвращает массив результатов в исходном порядке. `index` начинается с нуля. `accepted` и `already_accepted` возвращают один и тот же `review_id` при повторной отправке тех же данных. Изменения содержимого или связей под существующим внешним ID дают `example_conflict`, `run_conflict` или `result_conflict`. Сравниваются все поля соответствующего объекта, JSON-объекты сравниваются независимо от порядка ключей, массивы — с учётом порядка. Некорректный элемент получает `invalid_item`. Успешные соседние элементы сохраняются. Ошибки авторизации, тела запроса и недоступность БД возвращаются на уровне HTTP.

Конвертер `tools/build_import.py` читает зафиксированные артефакты v8, проверяет хеши манифеста и исходников и сохраняет флаг `synthetic`. Он переносит автоматические проверки по замечаниям и разрешённый контекст конвейера. Пакет этого этапа предназначен для внутреннего импорта. Экспертский пакет с разрешёнными для роли полями будет формироваться при реализации выдачи заданий.

## Проверка в Docker

Запустите сервисы командой `docker compose up --build --wait`. Соберите пакет из синтетического прогона v8, содержащего хотя бы один структурированный ответ. Команда `python tools/check_import.py .local/import.json` проверяет API и оставляет в локальном томе тестовые записи с флагом `synthetic` у прогона. Она проверяет авторизацию, повтор, конфликт ID, обработку смешанного пакета и параллельную отправку одной записи. Текущую версию миграции можно проверить командой `docker compose exec api alembic -c backend/alembic.ini current`.
