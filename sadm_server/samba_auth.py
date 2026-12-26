"""One LDAP SASL bind per process. Passwords enter over stdin, never argv."""
import os
import re
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Domain:
    realm: str
    netbios: str
    controller: str
    samba_version: str


def local_domain():
    import samba
    from samba.param import LoadParm

    lp = LoadParm()
    credentials = os.getenv("CREDENTIALS_DIRECTORY")
    if credentials:
        lp.load(os.path.join(credentials, "smb.conf"))
    else:
        lp.load_default()
    if lp.get("server role") != "active directory domain controller":
        raise RuntimeError("Samba must be configured as an AD DC")
    realm = lp.get("realm").upper()
    name = lp.get("netbios name")
    if not name or not realm or not lp.get("workgroup"):
        raise RuntimeError("Missing domain settings in smb.conf")
    host = f"{name}.{realm}".lower()
    return lp, Domain(realm, lp.get("workgroup").upper(), host, samba.version)


class Denied(Exception):
    pass


class InvalidCredentials(Exception):
    pass


def check_token(domain_sid, token, user_sid, account, requested):
    """Match the actual bound user and the exact domain's Domain Admins SID."""
    if not re.fullmatch(r"S-1-5-21-\d+-\d+-\d+", domain_sid):
        raise Denied
    if not token or user_sid != token[0] or not user_sid.startswith(domain_sid + "-"):
        raise Denied
    if account.casefold() != requested.casefold() or domain_sid + "-512" not in token[1:]:
        raise Denied


def authenticate(domain, username, password):
    import ldb
    from samba import gensec
    from samba.credentials import Credentials, MUST_USE_KERBEROS
    from samba.dcerpc.security import dom_sid
    from samba.ndr import ndr_unpack
    from samba.samdb import SamDB

    lp, info = local_domain()
    if domain.upper() != info.realm or not username or not password:
        raise InvalidCredentials
    creds = Credentials()
    creds.set_domain(info.netbios)
    creds.set_realm(info.realm)
    creds.set_username(username)
    creds.set_password(password)
    creds.set_kerberos_state(MUST_USE_KERBEROS)
    creds.set_gensec_features(creds.get_gensec_features() | gensec.FEATURE_SEAL)
    try:
        db = SamDB(url="ldap://" + info.controller, lp=lp, credentials=creds)
    except ldb.LdbError as exc:
        # Some Samba versions report an unsuccessful SASL bind as operationsError.
        if exc.args[0] == ldb.ERR_INVALID_CREDENTIALS or any(
            error in str(exc).upper() for error in (
                "LOGON_FAILURE", "WRONG_PASSWORD", "PREAUTH_FAILED", "PREAUTHENTICATION FAILED",
                "ACCOUNT_DISABLED", "PASSWORD_EXPIRED", "ACCOUNT_LOCKED_OUT", "NO_SUCH_USER",
                "CLIENT NOT FOUND", "KDC_ERR_C_PRINCIPAL_UNKNOWN", "KDC_ERR_CLIENT_REVOKED",
            )
        ):
            raise InvalidCredentials from None
        raise

    def sid(value):
        return str(ndr_unpack(dom_sid, value))

    base = db.get_default_basedn()
    domain_row = db.search(base=base, scope=ldb.SCOPE_BASE, attrs=["objectSid"])[0]
    domain_sid = sid(domain_row["objectSid"][0])
    # RootDSE tokenGroups is the security token of THIS LDAP connection.
    root = db.search(base="", scope=ldb.SCOPE_BASE, attrs=["tokenGroups", "vendorVersion"])[0]
    if "vendorVersion" in root:
        info = replace(info, samba_version=root["vendorVersion"][0].decode("utf-8", "replace"))
    if "tokenGroups" not in root:
        raise Denied
    token = [sid(value) for value in root["tokenGroups"]]
    result = db.search(
        base=base, scope=ldb.SCOPE_SUBTREE,
        expression=f"(&(sAMAccountType=805306368)(sAMAccountName={ldb.binary_encode(username)}))",
        attrs=["objectSid", "sAMAccountName"],
    )
    if len(result) != 1:
        raise Denied
    user = result[0]
    account = user["sAMAccountName"][0].decode("utf-8")
    check_token(domain_sid, token, sid(user["objectSid"][0]), account, username)
    return db, info, account, sid(user["objectSid"][0]), lp, creds
