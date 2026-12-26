import logging
import os

import uvicorn

from .api import create_app
from .backend import SambaBackend
from .tls import tls_files


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    backend = SambaBackend()
    cert, key = tls_files(backend.domain.controller)
    uvicorn.run(create_app(backend), host=os.getenv("SADM_BIND", "0.0.0.0"),
                port=8443, ssl_certfile=cert, ssl_keyfile=key,
                proxy_headers=False, access_log=False, workers=1, ws="none",
                limit_concurrency=64, timeout_keep_alive=5)


if __name__ == "__main__":
    main()
