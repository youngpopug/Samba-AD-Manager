# Устройство и разработка Samba AD Manager

[Описание и установка](../README.md)

## Компоненты

- `sadm_server/api.py` и `models.py` задают API, проверки входных данных, сроки сеанса и ограничения. Документация доступна по HTTPS на порте 8443 по путям `/docs` и `/openapi.json`. Совместимость с FastAPI 0.114 и Pydantic 2 сохранена.
- `sadm_server/backend.py`, `worker.py`, `samba_auth.py` запускают отдельный процесс на сеанс. Пароль входа передаётся по закрытому каналу stdin. Samba открывает LDAP с Kerberos и шифрованием SASL. Служба не использует общую административную учётную запись. При выходе, истечении 30 минут или перезапуске соединение закрывается. Всего доступно 24 сеанса и 4 параллельных обращения к Samba. Перед операциями повторно проверяются состояние учётной записи и наличие SID Domain Admins в её группах.
- `sadm_server/directory.py` работает через Samba Python API. Сервер ищет объекты по GUID внутри домена, проверяет тип, сверяет uSNChanged до изменения и ограничивает набор доступных полей. Пользовательский LDAP-фильтр или произвольный DN для записи API не принимает. Проверка версии не исключает гонку между чтением и записью в LDAP. Переименование CN и имени учётной записи требует двух действий. При сбое второго сервер пытается вернуть исходный CN. При ошибке обязательно перечитайте объект.
- `sadm_server/infrastructure.py`, `dns.py`, `policies.py` и `metrics.py` реализуют обращения к контроллеру и проверки. Входящая синхронизация запрашивается для существующей пары партнёра и раздела. Источник, DN и команды системы клиент задавать не может.
- `sadm_server/fsmo.py` проверяет назначение и выбранную цель по данным AD. Обычный перенос не переходит в захват при ошибке. `sadm_server/security.py` ограничивает делегирование четырьмя шаблонами для пользовательских OU. Сведения об общих правах пользователя рассчитываются по DACL и группам. `audit.py` сохраняет до 2 000 записей истории операций на сервере без содержимого запросов.
- `sadm_server/backup_service.py` работает от root с изолированной сетью. Запускается вместе с SADM как `samba-ad-manager-backup.service`. `backup_rpc.py` передаёт типизированные запросы через локальный сокет группы `sadm-ops`. Не добавляйте пользователей в эту группу. Полные снимки создаёт samba-tool. Приращения формирует `delta.py` по блокам временного снимка. Нужен запас места. Поддерживается до восьми приращений подряд от ручной полной копии. Плановые копии всегда полные. Развёртывание выполняется только в отдельный каталог без запуска или замены DC. Архивы, метаданные и результаты восстановления в `/var/lib/sadm-backup` нужно защищать как сам домен. Шифрование носителя и независимая внешняя копия организуются администратором.
- `sadm_server/tls.py` выпускает и обновляет штатный сертификат при запуске. При переходе с этапа 1 со штатным сертификатом скопируйте новый открытый сертификат и сверьте отпечаток. Сертификат и ключ организации можно задать отдельно.
- `sadm_client/` содержит клиент Qt. API вызывается в рабочем потоке. Список каталога запрашивается целиком с постраничным чтением LDAP, поиск и сортировка выполняются в памяти клиента. Максимум на один ответ — 32 МиБ. SQLite хранит только адрес сервера, путь к сертификату и 100 последних событий клиента с датой и типом. Данные AD, токены и пароли туда не записываются.
- `packaging/` содержит RPM spec, сценарии для DEB, службы systemd, шаблон настроек и исходники установщиков Windows и macOS. Команды сборки находятся в `scripts/` и `packaging/desktop/`.

## Обновление и сертификат организации

Перед обновлением дождитесь окончания резервного копирования и завершите сеансы SADM. Проверьте контрольные суммы и установите новые пакеты по [инструкции для своей системы](../README.md#установка). На контроллере проверьте обе службы командой `sudo systemctl is-active samba-ad-manager samba-ad-manager-backup`. Если изменился штатный сертификат, передайте на рабочую станцию его новую открытую копию и [сверьте SHA-256](../README.md#первое-подключение).

Для собственного сертификата укажите DNS-имя контроллера и используемые IP-адреса в поле SAN. Поместите сертификат сервера и промежуточную цепочку в `/etc/samba-ad-manager/fullchain.pem`, а соответствующий ключ без запроса пароля в `/etc/samba-ad-manager/tls.key`. Владельцем ключа должен быть root с правами на файл `0600`.

Откройте `sudo systemctl edit samba-ad-manager` и добавьте параметры передачи файлов службе.

```ini
[Service]
LoadCredential=tls.crt:/etc/samba-ad-manager/fullchain.pem
LoadCredential=tls.key:/etc/samba-ad-manager/tls.key
```

В `/etc/samba-ad-manager/server.env` раскомментируйте обе строки.

```ini
SADM_CERT=/run/credentials/samba-ad-manager.service/tls.crt
SADM_KEY=/run/credentials/samba-ad-manager.service/tls.key
```

Выполните `sudo systemctl daemon-reload` и `sudo systemctl restart samba-ad-manager`. На клиенте уберите старый самоподписанный сертификат и при необходимости выберите корневой сертификат организации в формате PEM. При обновлении сертификата организации перезапустите службу.

## REST API

Общий префикс `/api/v1`. В защищённых запросах нужен заголовок `Authorization: Bearer <token>`. Вход требует короткого имени пользователя. Значения `kind` — `user`, `group`, `computer`, `ou`. Идентификаторы объектов и целей — UUID. Для изменений существующих объектов передайте `version` из последней карточки.

| Запрос | Результат |
|---|---|
| GET /server | Домен, контроллер и версия API |
| POST /session | Авторизация администратора |
| GET /session, DELETE /session | Проверка или завершение сеанса |
| GET /directory | Объекты, расположения по умолчанию и GPO |
| GET /directory/{kind}/{uid} | Карточка объекта |
| POST /directory/{kind} | Создание |
| PATCH /directory/{kind}/{uid} | Изменение свойств |
| POST /directory/{kind}/{uid}/actions | Действие, включая членство, перемещение, смену пароля и специальные операции |
| DELETE /directory/{kind}/{uid}?version=N | Удаление одного объекта |
| GET /infra/{section} | overview, policies, dns, controllers, replication, fsmo, security, backups или diagnostics. Для security доступны object_id и subject, для policies и dns — policy и zone |
| POST /infra/policies | Операции GPO, привязки и делегирование |
| POST /infra/dns | Изменение зон и ресурсных записей |
| POST /infra/controllers | Изменение описания контроллера |
| POST /infra/replication | Запрос синхронизации входящей связи, KCC и интервал межсайтовой связи |
| POST /infra/fsmo | Перенос или захват одной роли с проверкой предыдущего владельца, версии и подтверждения |
| POST /infra/security | Создание, замена, отзыв разрешения, наследование, парольная политика |
| POST /infra/backups | Создание, проверка, восстановление, удаление, расписание и хранение. Для фоновых операций возвращаются id и queued, результат доступен через GET /infra/backups |

## Запуск из исходников

Клиент рассчитан на Linux, macOS и Windows с Python 3.11+ и PySide6 6.6.3.1+. Команды запуска из корня проекта для macOS и Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install 'PySide6-Essentials>=6.6.3.1,<7'
.venv/bin/python -m sadm_client
```

Команды запуска для Windows PowerShell

```powershell
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install "PySide6-Essentials>=6.6.3.1,<7"
.venv\Scripts\python.exe -m sadm_client
```

Сервер предназначен для Linux с Samba AD DC. В другом дистрибутиве понадобятся samba-tool с поддержкой domain backup offline и restore, системные Python-модули Samba и LDB, OpenSSL 3, iproute2, FastAPI, Pydantic 2, Uvicorn и соответствующие пути к `smb.conf` и Python. Пакетные сборки используют systemd. На контроллере с Debian или Ubuntu служба Samba называется `samba-ad-dc.service`, с Fedora и РЕД ОС — `samba.service`.

Для локальной разработки на Linux установите зависимости в отдельное окружение.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
```

## Сборка пакетов

Версия выпуска — **0.4.0**. Выполняйте команды из корня проекта в соответствующей системе. Для RPM нужны `rpm-build`, `tar` и `gzip`, для DEB нужен `dpkg-deb`. Включать в пакет локальное окружение Python не требуется.

| Система | Команда | Где искать результат |
|---|---|---|
| Debian 13 или Ubuntu 26.04 | `python3 scripts/build_debs.py` | `SADM/Debian-Ubuntu/` |
| Fedora 44 | `python3 scripts/build_rpms.py --fedora` | `SADM/Fedora44/0.4.0/` |
| РЕД ОС 8 | `python3 scripts/build_rpms.py` | `SADM/` |

После сборки перенесите пары пакетов вместе с их `SHA256SUMS` в указанные каталоги одного рабочего дерева. Запустите `python3 scripts/build_archives.py`. Скрипт проверит суммы и подготовит три ZIP и отдельный список их SHA-256 в `SADM/releases/0.4.0/`. Перед выпуском новой версии синхронизируйте номера версий в приложении, spec, сборочных сценариях и документации.

### Установщики для рабочих станций

Сборочные файлы находятся в `packaging/desktop/`. Для каждого запуска используйте пустой рабочий каталог. В примерах это `.build/desktop`. В подкаталог `licenses` поместите полные тексты [LGPL версии 3](https://www.gnu.org/licenses/lgpl-3.0.txt) и [GPL версии 3](https://www.gnu.org/licenses/gpl-3.0.txt) под именами `LGPL-3` и `GPL-3`. В Debian их можно скопировать из `/usr/share/common-licenses/`.

#### macOS

Нужны Command Line Tools и универсальный [Python 3.14.11 от Python.org](https://www.python.org/downloads/release/python-31411/). Окружение с Python только для arm64 не подходит для сборки Universal 2.

```bash
work="$PWD/.build/desktop"
mkdir -p "$work/licenses"
python3.14 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install PySide6-Essentials==6.10.3 pyinstaller==6.22.3 pillow==13.0.0
"$py" packaging/desktop/icons.py "$work"
bash packaging/desktop/macos.sh "$work" "$py"
```

Скрипт собирает приложение с локальной подписью ad hoc, проверяет его через `codesign` и формирует PKG с требованием macOS 15+. Обе архитектуры должны присутствовать в исполняемом файле, фреймворках и модулях Python. Для проверки распакуйте пакет в новый каталог.

```bash
pkgutil --expand-full "$work/out/Samba-AD-Manager-0.4.0-universal.pkg" "$work/check"
app="$work/check/client.pkg/Payload/Samba AD Manager.app"
codesign --verify --deep --strict "$app"
lipo -archs "$app/Contents/MacOS/Samba AD Manager"
"$app/Contents/MacOS/Samba AD Manager" --self-test
```

#### Windows x64

Кросс-сборка проверена на Debian 13 с пакетами `gcc-mingw-w64-x86-64-posix`, `binutils-mingw-w64-x86-64`, `nsis` и `7zip`. Исходные двоичные файлы берутся из встраиваемой версии CPython для Windows и колёс PySide6 и Shiboken. Скрипт `windows.py` сверяет их SHA-256 перед распаковкой, проверяет архитектуру и импорты DLL. При смене версии обновляйте список файлов и хеши после проверки источника.

```bash
work="$PWD/.build/desktop"
mkdir -p "$work/licenses" "$work/vendor"
cp /usr/share/common-licenses/{LGPL-3,GPL-3} "$work/licenses/"
python3 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install pefile==2024.8.26 PySide6-Essentials==6.10.3 pillow==13.0.0
curl -fL https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip \
  -o "$work/vendor/python-3.14.11-embed-amd64.zip"
"$py" -m pip download --only-binary=:all: --platform win_amd64 --python-version 314 \
  --implementation cp --abi cp314 -d "$work/vendor" PySide6-Essentials==6.10.3
"$py" packaging/desktop/icons.py "$work"
"$py" packaging/desktop/windows.py "$work"
bash packaging/desktop/windows.sh "$work"
```

Можно подготовить каталог `win` на macOS и перенести его вместе с `packaging/desktop` на сборочную машину Debian для последней команды. Сценарий извлекает файлы из результата NSIS и сверяет их с исходной сборкой. После установки на Windows для самопроверки выполните в PowerShell

```powershell
$client = "$env:LOCALAPPDATA\Programs\Samba AD Manager\Samba AD Manager.exe"
(Start-Process -FilePath $client -ArgumentList '--self-test' -Wait -PassThru).ExitCode
```

На обеих платформах режим `--self-test` создаёт окно подключения, загружает SVG, открывает SQLite в памяти и инициализирует TLS. При успехе процесс возвращает 0. Проверка не требует учётных данных и не обращается к контроллеру.

#### Архивы

Соберите EXE и PKG в одном каталоге `.build/desktop/out`. Из корня проекта запустите `python3 scripts/build_archives.py --desktop .build/desktop/out`. Рядом с тремя Linux-архивами появятся два ZIP с инструкциями и суммами установщиков. Общий `SHA256SUMS` обновляется после проверки прежних файлов. Установщики этого выпуска без подписей издателей. Для распространения через управляемую сеть согласуйте требования к Authenticode, Developer ID и нотариальному заверению до создания ZIP.

К выпуску в **GitHub Releases** приложите пять ZIP и общий `SHA256SUMS` из `SADM/releases/0.4.0/`. Перед публикацией сверьте названия с [таблицей в README](../README.md#скачать) и проверьте суммы из этого каталога командой `sha256sum -c SHA256SUMS` в Linux или `shasum -a 256 -c SHA256SUMS` в macOS. Сборочные файлы сохраняются локально и исключены из Git.

## Проверка выпуска 0.4.0

Клиентские сборки для Windows и macOS содержат Python 3.14.11 и PySide6 6.10.3. Для обеих проверены структура ZIP, встроенные инструкции, совпадение сумм установщиков и запуск без обращения к домену.

- **macOS**. Из финального PKG извлечено приложение. Проверены локальная подпись, путь установки, минимальная версия системы и наличие arm64 и x86_64 у всех 82 двоичных файлов. Самопроверка с интерфейсом Cocoa прошла на Apple Silicon. Установка в системный каталог, запуск на Intel и прохождение проверки Gatekeeper для файлов из Интернета не проверялись.
- **Windows x64**. После распаковки EXE все файлы сверены с исходной сборкой. В Wine 10 под QEMU проверены автоматическая установка, оба ярлыка, запись в списке приложений, самопроверка клиента с платформами Qt `windows` и `offscreen`, удаление программы. В среду Wine добавлена ICU 76.1 для имитации [системной библиотеки Windows](https://learn.microsoft.com/en-us/windows/win32/intl/international-components-for-unicode--icu-). Этот тест не покрывает запуск в самой Windows, SmartScreen и политики корпоративных компьютеров.

Перед развёртыванием на рабочих станциях проверьте установку под штатными политиками организации, вход на тестовом контроллере с проверкой его сертификата, загрузку разделов и завершение сеанса.

### Linux

| Тестовая среда | Python | Samba | FastAPI | PySide6 |
|---|---|---|---|---|
| Debian 13, arm64 | 3.13.5 | 4.22.11 | 0.115.11 | 6.8.2.1 |
| Ubuntu 26.04.1 LTS, arm64 | 3.14.4 | 4.23.6 | 0.118.0 | 6.10.2 |
| Fedora 44, aarch64 | 3.14.3 | 4.24.10 | 0.136.3 | 6.11.3 |
| РЕД ОС 8.0.3, x86_64 под QEMU | 3.11.18 | 4.23.12 | 0.114.2 | 6.6.3.1 |

В отдельных ВМ Debian, Ubuntu и Fedora проверены установка через APT или DNF, запуск двух служб, HTTPS по DNS-имени и IP, вход администратора, открытие 14 разделов клиента Qt в режиме offscreen, создание, изменение и удаление тестовых объектов, полные и инкрементальные копии с проверочным восстановлением. На Debian и Ubuntu проверено сохранение настроек при переустановке. Набор DEB одинаков для обеих систем. Проверка РЕД ОС выполнена при подготовке четвёртого этапа, для архива взяты те же RPM с повторной проверкой контрольных сумм. Доступность зависимостей для каждой другой версии ОС и архитектуры отдельно не проверялась.

При сборке серверного пакета учитывайте, что `samba-tool domain backup offline` использует `tdbbackup`. В DEB зависимость от `tdb-tools` указана явно. Системные зависимости для Python следует устанавливать из репозиториев дистрибутива. В Ubuntu пакет [python3-fastapi](https://packages.ubuntu.com/resolute/python3-fastapi) находится в Universe. В Debian [QtSvg для PySide6](https://packages.debian.org/trixie/python3-pyside6.qtsvg) поставляется отдельным пакетом.

На РЕД ОС 8.0.3 под QEMU дополнительно проверены обновление пакетов с версии 0.3.0 и сохранение изменённого `server.env`. При подготовке выпуска на macOS прошёл 81 автоматический тест API, клиента Qt, аудита, резервного копирования, профилей GPO, метрик, изоляции процессов и TLS.
