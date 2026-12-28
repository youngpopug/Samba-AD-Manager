"""One systemd socket activation per operation. No access to the controller's backup directory."""
from base64 import b64encode
from contextlib import closing, contextmanager
import hashlib
from io import BytesIO
import json
import os
import re
import socket
import sys

from .delta import Refused


def copy(source, dest, length):
    while length:
        chunk = source.read(min(length, 65536))
        if not chunk:
            raise Refused("integrity")
        dest.write(chunk)
        length -= len(chunk)


@contextmanager
def smb(cfg):
    from samba.samba3 import libsmb_samba_internal as lib, param
    from samba.dcerpc import security
    from samba import credentials
    params = param.get_context()
    params.load("/dev/null")
    creds = credentials.Credentials()
    creds.set_workstation("SADM")
    creds.set_username(cfg["user"])
    creds.set_domain(cfg["domain"] or "WORKGROUP")
    creds.set_password(cfg["secret"])
    creds.set_smb_encryption(credentials.SMB_ENCRYPTION_REQUIRED)
    creds.set_kerberos_state(credentials.DONT_USE_KERBEROS)
    client = lib.Conn(cfg["host"], cfg["share"], lp=params, creds=creds)
    client.settimeout(15000)

    def transfer(action, name, stream, length):
        path = "/".join(filter(None, (cfg["path"], name))).replace("/", "\\")
        if action == "delete":
            client.unlink(path)
            return
        writing = action == "put"
        handle = client.create(path, DesiredAccess=security.SEC_FILE_WRITE_DATA if writing else security.SEC_FILE_READ_DATA,
                               CreateDisposition=lib.FILE_CREATE if writing else lib.FILE_OPEN)
        try:
            offset = 0
            while offset < length:
                count = min(65536, length-offset)
                if writing:
                    data = stream.read(count)
                    if len(data) != count or client.write(handle, data, offset) != count:
                        raise Refused("storage_write")
                else:
                    data = client.read(handle, offset, count)
                    if not data:
                        raise Refused("integrity")
                    stream.write(data)
                offset += len(data)
        finally:
            client.close(handle)
    yield transfer


@contextmanager
def sftp(cfg):
    import paramiko
    with socket.create_connection((cfg["host"], cfg["port"]), timeout=8) as sock:
        with paramiko.Transport(sock) as transport:
            transport.start_client(timeout=8)
            server_key = transport.get_remote_server_key().asbytes()
            actual = "SHA256:" + b64encode(hashlib.sha256(server_key).digest()).decode().rstrip("=")
            if actual != cfg["fingerprint"]:
                raise Refused("storage_pin")
            transport.auth_password(cfg["user"],cfg["secret"],fallback=False)
            with paramiko.SFTPClient.from_transport(transport) as client:
                client.get_channel().settimeout(15)

                def transfer(action, name, stream, length):
                    path = cfg["path"].rstrip("/") + "/" + name
                    if action == "delete":
                        client.remove(path)
                    elif action == "put":
                        with client.open(path, "wx") as f:
                            f.chmod(0o600)
                            copy(stream, f, length)
                    else:
                        with client.open(path, "rb") as f:
                            if f.stat().st_size != length:
                                raise Refused("integrity")
                            copy(f, stream, length)
                yield transfer


@contextmanager
def s3(cfg):
    import boto3
    from botocore.config import Config
    options = Config(connect_timeout=5, read_timeout=12, retries={"total_max_attempts":1},
                     s3={"addressing_style":"path"}, signature_version="s3v4")
    with closing(boto3.client("s3",endpoint_url=f'https://{cfg["host"]}:{cfg["port"]}', region_name=cfg["region"],
                      aws_access_key_id=cfg["user"], aws_secret_access_key=cfg["secret"], config=options,
                      verify="/etc/ssl/certs/ca-certificates.crt" if os.path.isfile("/etc/ssl/certs/ca-certificates.crt")
                      else "/etc/pki/tls/certs/ca-bundle.crt")) as client:
        def transfer(action, name, stream, length):
            params = dict(Bucket=cfg["bucket"], Key="/".join(filter(None,(cfg["path"],name))))
            if action == "delete":
                client.delete_object(**params)
            elif action == "put":
                client.upload_fileobj(Fileobj=stream, **params)
            else:
                result = client.get_object(**params)
                body = result["Body"]
                try:
                    if result["ContentLength"] != length:
                        raise Refused("integrity")
                    copy(body, stream, length)
                finally:
                    body.close()
        yield transfer


def run(config, action, name, limit, fd=None):
    if not re.fullmatch(r"sadm-probe-[a-f0-9]{32}|[a-f0-9-]{36}\.(tar|sadm)\.bz2",name):
        raise Refused("invalid")
    connect = {"smb":smb, "nas":smb, "sftp":sftp, "s3":s3}[config["kind"]]
    with connect(config) as transfer:
        if action == "probe":
            sample = os.urandom(48)
            try:
                transfer("put",name,BytesIO(sample),len(sample))
                try:
                    reply = BytesIO()
                    transfer("get",name,reply,len(sample))
                    if reply.getvalue() != sample:
                        raise Refused("storage_write")
                finally:
                    try:
                        transfer("delete",name,None,0)
                    except Exception:
                        raise Refused("storage_cleanup") from None
            except Refused:
                raise
            except Exception:
                raise Refused("storage_write") from None
        elif action == "delete":
            transfer(action,name,None,0)
        elif action in ("put","get"):
            with os.fdopen(fd,"rb" if action=="put" else "wb") as stream:
                transfer(action,name,stream,limit)
        else:
            raise Refused("invalid")


def main():
    with socket.socket(fileno=0) as conn:
        status = "storage_offline"
        try:
            header, fds, _, _ = socket.recv_fds(conn, 32768, 1)
            while b"\n" not in header and len(header)<32768:
                piece = conn.recv(4096)
                if not piece:
                    break
                header += piece
            run(**json.loads(header), fd=fds[0] if fds else None)
            status = "ok"
        except ImportError:
            status = "storage_dependency"
        except Refused as exc:
            status = str(exc)
        except Exception as exc:
            print("Transfer failed:",type(exc).__name__,file=sys.stderr)
        conn.sendall(status.encode()+b"\n")


if __name__ == "__main__":
    main()

