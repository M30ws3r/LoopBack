"""`python -m app` — HTTPS 로만 서버를 띄운다. 인증서가 없으면 시작하지 않는다(평문 HTTP 리스너 없음)."""
import logging
import sys

import uvicorn

from .envfile import load_dotenv

load_dotenv()  # .env 를 먼저 읽어야 아래 설정에 반영된다

from .config import settings  # noqa: E402


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not settings.tls_cert.exists() or not settings.tls_key.exists():
        sys.exit("TLS 인증서가 없습니다. 먼저 `python scripts/gen_dev_cert.py` 를 실행하세요.")
    if not settings.keyring_file.exists():
        import os
        if not os.getenv("LOOPBACK_KEYRING"):
            sys.exit("암호화 키링이 없습니다. 먼저 `python scripts/init_secrets.py` 를 실행하세요.")
    from .main import create_app

    uvicorn.run(create_app(), host="127.0.0.1", port=8443,
                ssl_certfile=str(settings.tls_cert), ssl_keyfile=str(settings.tls_key),
                server_header=False, proxy_headers=False)


if __name__ == "__main__":
    main()
