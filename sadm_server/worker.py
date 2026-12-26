from dataclasses import asdict
import json
import sys

from .samba_auth import authenticate, local_domain, Denied, InvalidCredentials


def report(**reply):
    data = json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) >= 32 * 1024 * 1024 - 1:
        data = b'{"error":"too_large"}'
    sys.stdout.buffer.write(data + b"\n")
    sys.stdout.buffer.flush()


def run():
    try:
        auth = json.loads(sys.stdin.buffer.readline())
        if auth is None:
            report(data=asdict(local_domain()[1]))
            return
        from .directory import Directory, Problem, ldap_problem
        import ldb
        directory = Directory(*authenticate(**auth))
        del auth
        report(data={"username": directory.account, "samba_version": directory.info.samba_version})
        for line in sys.stdin.buffer:
            cmd = json.loads(line)
            del line
            try:
                report(data=directory.execute(cmd))
            except Problem as exc:
                report(error=str(exc))
            except ldb.LdbError as exc:
                print("LDAP operation failed", cmd["op"], exc.args[0], file=sys.stderr)
                report(error=ldap_problem(exc))
            except Exception as exc:
                # A failed RPC must not tear down the LDAP session or disclose its arguments.
                print("Operation failed", cmd["op"], cmd["kind"], type(exc).__name__, file=sys.stderr)
                report(error="operation")
            finally:
                del cmd
    except InvalidCredentials:
        report(error="credentials")
    except Denied:
        report(error="denied")
    except Exception as exc:
        # Keep submitted values, LDAP attributes and tracebacks out of journald.
        print("Samba backend failure:", type(exc).__name__, file=sys.stderr)
        report(error="backend")
