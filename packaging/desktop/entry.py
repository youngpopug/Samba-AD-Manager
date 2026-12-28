"""Entry point for the standalone SADM clients."""
import os
from pathlib import Path
import ssl
import sys

if sys.platform == "darwin":
    # The python.org build normally looks for a certificate bundle outside the app.
    os.environ.setdefault("SSL_CERT_FILE", "/etc/ssl/cert.pem")

from sadm_client.app import ASSETS, QApplication, QIcon, Store, Window, main


def self_test():
    """Exercise the packaged client without touching the user's preferences or AD."""
    app = QApplication([sys.argv[0]])
    window = Window(Store(Path(":memory:")))
    window.show()
    app.processEvents()
    if not window.login.isVisible():
        raise RuntimeError("Login screen unavailable")
    for filename in ("logo.svg", "badge.svg", "rack.svg"):
        if QIcon(str(ASSETS / filename)).pixmap(64, 64).isNull():
            raise RuntimeError(filename)
    if not ssl.create_default_context().check_hostname:
        raise RuntimeError("TLS verification is disabled")
    from sadm_client.dashboard import Dashboard
    dashboard = Dashboard(dict(realm="EXAMPLE.TEST", netbios="EXAMPLE", username="Demo",
                               controller="dc.example.test", samba_version="—", expires_in=1800), window.store)
    dashboard.select(14)
    settings = dashboard.settings
    for i in range(6):
        settings.tabs.setCurrentIndex(i)
        app.processEvents()
    settings.previews["light"].click()
    settings.commit()
    if window.store.settings()["theme"] != "light" or settings.tabs.count() != 6:
        raise RuntimeError("Settings unavailable")
    from sadm_client import i18n
    settings.edit("language","en")
    settings.commit()
    i18n.set_language(window.store.settings()["language"])
    english = Dashboard(dashboard.identity, window.store)
    english.select(14)
    editor = english.settings
    editor.tabs.setCurrentIndex(3)
    editor.location.setCurrentIndex(5)
    if (english.heading.text() != "Settings" or editor.location.count() != 6
            or editor.storage_labels["bucket"].text() != "Bucket"
            or editor.storage_inputs["bucket"].parentWidget().isHidden()):
        raise RuntimeError("English storage editor unavailable")
    english.close()
    dashboard.close()
    window.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    else:
        main()
