from dataclasses import dataclass
import http.client
from ipaddress import ip_address
import json
import re
import socket
import ssl
from urllib.parse import urlsplit
from .preferences import current


class ClientError(Exception):
    pass


class SessionExpired(ClientError):
    pass


def parse_host(value):
    text = value.strip()
    try:
        return ip_address(text).compressed
    except ValueError:
        pass
    try:
        url = urlsplit(text if "://" in text else "https://" + text)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.port not in (8443, None) or url.path not in ("", "/")
                or url.query or url.fragment or any(x.isspace() for x in text)):
            raise ValueError
        name = url.hostname.encode("idna").decode("ascii")
        if ":" in name:
            return ip_address(name).compressed
        if len(name) > 253 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s)
                                      for s in name.split(".")):
            raise ValueError
        return name
    except (UnicodeError, ValueError):
        raise ClientError("Укажите имя сервера или IP-адрес. Порт службы — 8443.") from None


@dataclass(frozen=True)
class Connection:
    host: str
    ca: str = ""

    def request(self, method, path, *, data=None, token="", timeout=16):
        try:
            context = ssl.create_default_context(cafile=self.ca or None)
        except (OSError, ValueError):
            raise ClientError("Не удалось прочитать сертификат. Выберите файл PEM или CRT.") from None
        conn = http.client.HTTPSConnection(self.host, 8443, context=context, timeout=timeout)
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if data:
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, "/api/v1/" + path,
                         json.dumps(data, ensure_ascii=False).encode() if data else None, headers)
            response = conn.getresponse()
            if response.status == 401 and token:
                raise SessionExpired("Сеанс завершён. Войдите заново.")
            if response.status == 204 and method == "DELETE":
                return {}
            if response.status != 200:
                if path.startswith(("directory", "infra")):
                    try:
                        reason = json.loads(response.read(4096)).get("detail", "")
                    except (ValueError, AttributeError):
                        reason = ""
                    if isinstance(reason, str) and reason in DIRECTORY_ERRORS:
                        raise ClientError(DIRECTORY_ERRORS[reason])

                raise ClientError({
                    401: "Не удалось войти. Проверьте имя пользователя и пароль.",
                    403: "Нет доступа. Требуется членство в группе Domain Admins.",
                    422: "Проверьте введённые данные.",
                    429: "Слишком много попыток. Повторите вход через минуту.",
                    503: "Служба не смогла связаться с Samba AD.",
                }.get(response.status, f"Ошибка службы SADM (HTTP {response.status})."))
            obj = json.loads(response.read(32 * 1024 * 1024))
            if not isinstance(obj, dict):
                raise ValueError
            return obj
        except ssl.SSLCertVerificationError as exc:
            if exc.verify_code in (62, 64):
                raise ClientError("Сертификат не содержит указанное имя или IP-адрес. Проверьте SAN.") from None
            if exc.verify_code in (9, 10):
                raise ClientError("Проверьте срок действия сертификата и время на клиенте.") from None
            raise ClientError("Проверьте имя сервера, срок и цепочку доверия сертификата.") from None
        except ssl.SSLError:
            raise ClientError("Сервер не установил защищённое соединение TLS.") from None
        except socket.gaierror:
            raise ClientError("Сервер не найден. Проверьте адрес и DNS.") from None
        except TimeoutError:
            raise ClientError("Время ожидания ответа истекло.") from None
        except (OSError, http.client.HTTPException):
            raise ClientError("Нет подключения. Проверьте адрес и доступность TCP 8443.") from None
        except ValueError:
            raise ClientError("Служба вернула некорректный ответ.") from None
        finally:
            conn.close()

    def probe(self, timeout=None):
        info = self.request("GET", "server", timeout=timeout or current["connect_timeout"])
        if (info.get("service") != "SADM" or info.get("api") != 1
                or not isinstance(info.get("realm"), str) or not info["realm"]):
            raise ClientError("Сервер не поддерживает SADM API v1.")
        return info["realm"]

    def login(self, realm, username, password):
        data = self.request("POST", "session",
                            data=dict(domain=realm, username=username, password=password), timeout=current["connect_timeout"])
        if (data.get("realm") != realm or not all(isinstance(data.get(k), str) and data[k]
                for k in ("access_token", "username", "controller", "netbios", "samba_version"))
                or not isinstance(data.get("expires_in"), int) or data["expires_in"] <= 0):
            raise ClientError("Не удалось подтвердить сеанс.")
        return data

    def check(self, token):
        try:
            return self.request("GET", "session", token=token, timeout=current["connect_timeout"])
        except SessionExpired:
            raise
        except ClientError as error:
            if current["retry"] and str(error).startswith(("Нет подключения","Время ожидания ответа истекло")):
                return self.request("GET", "session", token=token, timeout=current["connect_timeout"])
            raise

    def logout(self, token):
        return self.request("DELETE", "session", token=token, timeout=3)


DIRECTORY_ERRORS = {
    "confirm": "Подтверждение не совпадает. Повторно проверьте выбранный объект.",
    "bad_target": "Выберите другой доступный контроллер домена с правом записи.",
    "role_failed": "Samba не подтвердила смену владельца. Сверьте права и владельцев на обоих DC.",
    "seize_blocked": "Захват возможен только на текущем DC после окончательного вывода прежнего владельца.",
    "offline": "Нет ответа от прежнего владельца. Проверьте DNS и связь.",
    "dependent": "Сначала удалите зависимые инкрементальные копии.",
    "bad_base": "Выберите исправную ручную копию. Поддерживается до восьми приращений.",
    "backup_busy": "На сервере уже выполняется задание резервного копирования.",
    "vault_offline": "Служба копирования недоступна. Проверьте samba-ad-manager-backup.service.",
    "backup_failed": "Операция с архивом не завершена. Проверьте службу и свободное место.",
    "operation": "Сбой операции Samba. Обновите данные и проверьте журнал SADM.",
    "linked": "Сначала удалите связи политики с доменом, сайтами и подразделениями.",
    "zone_not_empty": "В зоне остались записи. Проверьте их перед удалением зоны.",
    "gpt": "Версии AD и SYSVOL расходятся или GPT.INI недоступен. Проверьте репликацию.",
    "missing": "Объект не найден. Обновите список.",
    "stale": "Объект уже изменён. Обновите список и повторите операцию.",
    "forbidden": "Операция запрещена для этого объекта или недостаточно прав.",
    "constraint": "Ограничение Samba AD. Проверьте свойства, состав группы и политику паролей.",
    "password_policy": "Пароль отклонён политикой домена.",
    "not_empty": "В подразделении есть объекты. Сначала переместите их.",
    "duplicate": "Такой объект, участник или связь уже существует.",
    "cycle": "Недопустимая вложенность или повторное членство.",
    "partial": "Операция выполнена частично. Обновите список и проверьте свойства.",
    "too_large": "Ответ каталога слишком велик.",
    "backend": "Не удалось выполнить операцию LDAP. Проверьте журнал SADM.",
    "invalid": "Проверьте имя, расположение и параметры объекта.",
}
