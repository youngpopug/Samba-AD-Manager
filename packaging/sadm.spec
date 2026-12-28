Name: samba-ad-manager
Version: 0.5.1
Release: 1%{?dist}
Summary: Graphical management console for Samba Active Directory
License: LicenseRef-Unspecified
Source0: %{name}-%{version}.tar.gz
BuildArch: noarch
AutoReqProv: no
%global debug_package %{nil}

%description
Samba AD Manager server and client.

%package server
Summary: Samba AD Manager HTTPS service for a Samba AD DC
Requires: python3 >= 3.11
Recommends: python3-paramiko python3-boto3
Requires: python3-samba python3-samba-dc python3-ldb samba-tools
%if 0%{?sadm_fedora}
Requires: samba-dc
%endif
Requires(pre): shadow-utils
Requires: (python3-fastapi >= 0.114 or python3-fastapi-slim >= 0.114 or python-fastapi >= 0.114 or python3dist(fastapi) >= 0.114)
Requires: python3-pydantic >= 2
Requires: python3-pydantic < 3
Requires: python3-uvicorn >= 0.29
Requires: openssl >= 3
Requires: iproute
Requires: systemd >= 247
Requires(post): systemd
Requires(preun): systemd
Requires(postun): systemd

%description server
FastAPI server for authenticated access to a local Samba AD controller.

%package client
Summary: Samba AD Manager Qt client
Requires: python3 >= 3.11
Requires: python3-pyside6 >= 6.6.3.1
Requires: ca-certificates

%description client
PySide6 desktop application for connections to a Samba AD Manager server.

%prep
%setup -q

%install
root=%{buildroot}
lib=$root/usr/lib/samba-ad-manager
install -d "$root/usr/lib/systemd/system" "$root/etc/samba-ad-manager" "$root/usr/bin"
install -d "$root/usr/share/applications" "$root/usr/share/icons/hicolor/scalable/apps"
install -d "$lib/sadm_server" "$lib/sadm_client/assets"
install -m 0644 sadm_server/*.py "$lib/sadm_server/"
install -m 0644 sadm_client/schedule.py "$lib/sadm_server/schedule.py"
install -m 0644 sadm_client/*.py "$lib/sadm_client/"
install -m 0644 sadm_client/assets/*.svg "$lib/sadm_client/assets/"
install -m 0644 packaging/samba-ad-manager.service "$root/usr/lib/systemd/system/samba-ad-manager.service"
install -m 0644 packaging/samba-ad-manager-backup.service "$root/usr/lib/systemd/system/samba-ad-manager-backup.service"
install -m 0644 packaging/samba-ad-manager-transfer.socket "$root/usr/lib/systemd/system/samba-ad-manager-transfer.socket"
install -m 0644 packaging/samba-ad-manager-transfer@.service "$root/usr/lib/systemd/system/samba-ad-manager-transfer@.service"
install -m 0644 packaging/server.env "$root/etc/samba-ad-manager/server.env"
install -m 0755 packaging/samba-ad-manager "$root/usr/bin/samba-ad-manager"
install -m 0644 packaging/samba-ad-manager.desktop "$root/usr/share/applications/samba-ad-manager.desktop"
install -m 0644 sadm_client/assets/logo.svg "$root/usr/share/icons/hicolor/scalable/apps/samba-ad-manager.svg"

%pre server
getent group sadm-ops >/dev/null || groupadd --system sadm-ops

%post server
systemctl daemon-reload >/dev/null 2>&1 || :

%preun server
if [ "$1" -eq 0 ]; then
    systemctl stop samba-ad-manager-backup.service >/dev/null 2>&1 || :
    systemctl disable --now samba-ad-manager.service >/dev/null 2>&1 || :
fi

%postun server
systemctl daemon-reload >/dev/null 2>&1 || :
if [ "$1" -ge 1 ]; then
    systemctl try-restart samba-ad-manager.service >/dev/null 2>&1 || :
fi

%files server
%defattr(-,root,root,-)
%dir /usr/lib/samba-ad-manager
/usr/lib/samba-ad-manager/sadm_server
/usr/lib/systemd/system/samba-ad-manager.service
/usr/lib/systemd/system/samba-ad-manager-backup.service
/usr/lib/systemd/system/samba-ad-manager-transfer.socket
/usr/lib/systemd/system/samba-ad-manager-transfer@.service
%dir /etc/samba-ad-manager
%config(noreplace) /etc/samba-ad-manager/server.env

%files client
%defattr(-,root,root,-)
%dir /usr/lib/samba-ad-manager
/usr/lib/samba-ad-manager/sadm_client
/usr/bin/samba-ad-manager
/usr/share/applications/samba-ad-manager.desktop
/usr/share/icons/hicolor/scalable/apps/samba-ad-manager.svg

%changelog
* Mon Dec 28 2026 SADM <sadm@localhost> - 0.5.1-1
- Add backup destinations, write checks and English UI.
* Sun Dec 27 2026 SADM <sadm@localhost> - 0.5.0-1
- Add client settings, light theme and calendar schedules.
* Fri Dec 25 2026 SADM <sadm@localhost> - 0.4.0-1
- Add FSMO, security, local backups and the isolated backup service.
