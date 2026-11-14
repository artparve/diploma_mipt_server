# Резервные копии PostgreSQL через Syncthing

PostgreSQL запланирован в [спецификации платформы](dataset/2026-11-11-dataset-structure.md). Связь Syncthing можно проверить уже сейчас. После подключения базы сервер будет создавать согласованный снимок через `pg_dump`, а Syncthing будет доставлять готовый файл на Windows. В общую папку помещаются только выгрузки. Каталог данных PostgreSQL должен находиться за её пределами. [Документация PostgreSQL](https://www.postgresql.org/docs/current/app-pgdump.html)

## Настройка сервера

Пример для Ubuntu или Debian с systemd. Выполните команды от root. В примере `ccrqs-sync` — отдельный пользователь Linux для Syncthing и выгрузки. Если Syncthing уже запущен, сначала проверьте, под каким пользователем он работает, и используйте его пути и службу.

```bash
systemctl list-units --all 'syncthing@*.service'
apt update
apt install syncthing
id ccrqs-sync >/dev/null 2>&1 || adduser --disabled-password --gecos "" ccrqs-sync
systemctl enable --now syncthing@ccrqs-sync.service
systemctl status syncthing@ccrqs-sync.service --no-pager
runuser -l ccrqs-sync -c 'install -d -m 700 "$HOME/ccrqs-sync/exports" "$HOME/ccrqs-sync/staging" "$HOME/.local/bin"'
runuser -l ccrqs-sync -c 'realpath "$HOME/ccrqs-sync/exports"'
```

Служба стартует после перезагрузки сервера. Для пакета с шаблоном службы можно использовать [официальный APT-репозиторий Syncthing](https://apt.syncthing.net/). [Автозапуск Syncthing](https://docs.syncthing.net/users/autostart.html)

## Панели управления и SSH-туннель

На Windows распакуйте [Syncthing](https://syncthing.net/downloads/) в постоянную папку, запустите `syncthing.exe` и откройте `http://127.0.0.1:8384`. Для запуска при входе в Windows добавьте в `shell:startup` ярлык на `syncthing.exe` с аргументами `--no-console --no-browser`. [Автозапуск на Windows](https://docs.syncthing.net/users/autostart.html#windows)

Серверную панель оставьте на `127.0.0.1:8384`. Откройте туннель из PowerShell под своим SSH-логином. Ниже использован адрес из README. Подставьте фактический хост, если он переопределён через `DEPLOY_HOST`.

```powershell
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18384:127.0.0.1:8384 root@185.182.108.53
```

Введите команду одной строкой. Если при копировании в конце появился символ `\`, удалите его. Ввод пароля скрыт. После входа команда с `-N` держит туннель открытым и обычно ничего не выводит. Оставьте PowerShell открытым и в браузере перейдите на `http://127.0.0.1:18384`. Туннель нужен только для доступа к панели. [Доступ через SSH](https://docs.syncthing.net/users/faq.html#how-do-i-access-the-web-gui-from-another-computer)

Если панель недоступна, закройте туннель через `Ctrl+C` и повторите команду с `-v` вместо `-N`. В открывшейся консоли на сервере проверьте службу и HTTP-ответ:

```bash
systemctl list-units --all 'syncthing@*.service'
journalctl -u syncthing@ccrqs-sync.service -n 30 --no-pager
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' --max-time 5 http://127.0.0.1:8384/
```

- `HTTP 200` или `401` означает, что панель на сервере отвечает. Повторите запрос к порту `18384` из браузера и посмотрите вывод SSH.
- `Connection refused` при запуске `curl` на сервере означает, что на `127.0.0.1:8384` никто не слушает. Проверьте журнал службы и адрес панели.
- `administratively prohibited` при открытии страницы означает, что SSH-сервер запретил проброс. Ошибка `Address already in use` при запуске туннеля означает, что локальный порт занят. Для второго случая можно заменить `18384` в команде и браузере на свободный порт. [Параметры SSH](https://man.openbsd.org/ssh_config#ExitOnForwardFailure)

## Связь устройств и общая папка

1. В обеих панелях откройте **Actions → Show ID**. Через **Add Remote Device** добавьте ID второго устройства.
2. На сервере через **Add Folder** добавьте путь, который вывел `realpath`. Задайте Folder ID `ccrqs-db-exports`, тип **Send Only** и поделитесь папкой с Windows.
3. На Windows примите приглашение. Выберите отдельную папку, например `C:\Users\ArtemP\CCRQS\backups`, и тип **Receive Only**. В **File Versioning** можно включить **Simple File Versioning** и указать, сколько предыдущих версий хранить. Удаления с сервера доходят до Windows, поэтому хранение версий пригодится и при случайном удалении.
4. Создайте временный файл в серверной папке `exports` и убедитесь, что он появился на Windows, а папка перешла в **Up to Date**. Удалите тестовый файл на сервере.

Начать можно с настроек сети по умолчанию. Если соединение через Relay слишком медленное, разрешите на сервере входящий `22000/TCP` и укажите на Windows адрес серверного устройства `tcp://185.182.108.53:22000`, подставив фактический IP. [Подключение устройств](https://docs.syncthing.net/intro/getting-started) · [Типы папок](https://docs.syncthing.net/users/foldertypes.html) · [Хранение версий](https://docs.syncthing.net/users/versioning.html) · [Сетевые порты](https://docs.syncthing.net/users/firewall.html)

## Автоматическая выгрузка PostgreSQL

Выполните этот шаг после появления базы. Пример предполагает, что PostgreSQL доступен на `127.0.0.1:5432`, база называется `ccrqs`, а роль `ccrqs_backup` имеет права на подключение и чтение объектов, нужных для полной выгрузки. Установите клиентские утилиты PostgreSQL версии сервера или новее. При парольной аутентификации запишите строку `127.0.0.1:5432:ccrqs:ccrqs_backup:ПАРОЛЬ` в `~/.pgpass` пользователя выгрузки и назначьте права `0600`. [Документация `pg_dump`](https://www.postgresql.org/docs/current/app-pgdump.html) · [Файл `.pgpass`](https://www.postgresql.org/docs/current/libpq-pgpass.html)

Войдите под пользователем Syncthing (для примера выше команда от root — `runuser -l ccrqs-sync`) и сохраните следующий скрипт в `~/.local/bin/ccrqs-export`.

```bash
#!/bin/bash
set -eu
umask 077

base="$HOME/ccrqs-sync"
tmp=$(mktemp "$base/staging/ccrqs.XXXXXX")
trap 'rm -f -- "$tmp"' EXIT

pg_dump -h 127.0.0.1 -p 5432 -U ccrqs_backup -d ccrqs -w -Fc -f "$tmp"
mv -f -- "$tmp" "$base/exports/ccrqs.dump"
```

Держите `staging` и `exports` на одной файловой системе. Дамп создаётся вне общей папки, а затем одним переименованием заменяет предыдущий. Если `pg_dump` завершится ошибкой, предыдущий дамп останется доступен.

```bash
chmod 700 "$HOME/.local/bin/ccrqs-export"
"$HOME/.local/bin/ccrqs-export"
pg_restore --list "$HOME/ccrqs-sync/exports/ccrqs.dump"
crontab -e
```

После успешного пробного запуска добавьте в crontab этого пользователя строку для выгрузки каждые 15 минут. `flock` предотвращает одновременные запуски по расписанию. При сбое проверьте `~/ccrqs-sync/export.log`.

```cron
*/15 * * * * flock -n "$HOME/ccrqs-sync/staging/export.lock" "$HOME/.local/bin/ccrqs-export" >>"$HOME/ccrqs-sync/export.log" 2>&1
```

## Проверка восстановления

На Windows убедитесь, что `ccrqs.dump` появился и обновился после очередного запуска. Для проверки восстановите полученный файл в новую пустую локальную базу и проверьте, что ожидаемые таблицы и записи читаются. Команды рассчитаны на PowerShell с клиентом PostgreSQL в `PATH` и локальной ролью с правом создавать базы. При необходимости задайте параметры подключения `-h`, `-p` и `-U` для обеих команд.

```powershell
createdb -T template0 ccrqs_restore_test
if ($LASTEXITCODE -ne 0) { throw 'Не удалось создать новую тестовую базу' }
pg_restore --single-transaction --no-owner --no-privileges -d ccrqs_restore_test "$env:USERPROFILE\CCRQS\backups\ccrqs.dump"
if ($LASTEXITCODE -ne 0) { throw 'Не удалось восстановить дамп' }
```

Syncthing обновляет архив на Windows. Для обновления локальной базы нужен отдельный запуск `pg_restore`. При проверке используйте клиент `pg_restore` той же версии, что и `pg_dump` на сервере. [Восстановление PostgreSQL](https://www.postgresql.org/docs/current/app-pgrestore.html)
