"""암호화 키링 생성 / 교체.

  python scripts/init_secrets.py            # .secrets/keyring.json 새로 생성 (이미 있으면 중단)
  python scripts/init_secrets.py --rotate   # 새 KEK 추가 → 모든 사용자 DEK 를 새 KEK 로 다시 감싸기

키링 파일은 저장소에 커밋하지 않는다(.gitignore). 운영에서는 이 파일 대신
LOOPBACK_KEYRING 환경변수(시크릿 매니저 주입) 또는 KMS 를 쓴다.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.security.crypto import Crypto, Keyring  # noqa: E402

path = settings.keyring_file
path.parent.mkdir(parents=True, exist_ok=True)


def write(data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


if "--rotate" in sys.argv:
    from app.db import DB

    data = json.loads(path.read_text(encoding="utf-8"))
    backup = path.with_name(f"keyring.before-{data['active_kek']}.json")
    backup.write_text(json.dumps(data, indent=2), encoding="utf-8")  # 되돌릴 수 있게 이전 키링 보관
    data = Keyring.rotate(data)
    write(data)
    crypto = Crypto(Keyring.load(path))
    db = DB(settings.db_path)
    n = 0
    for row in db.all("SELECT id, dek_wrapped, kek_id FROM users"):
        wrapped, kid = crypto.rewrap_dek(row["dek_wrapped"], row["id"], row["kek_id"])
        db.execute("UPDATE users SET dek_wrapped = ?, kek_id = ? WHERE id = ?", (wrapped, kid, row["id"]))
        n += 1
    print(f"새 KEK {data['active_kek']} 로 {n}명의 DEK 를 다시 감쌌습니다. 이전 키링: {backup.name}")
else:
    if path.exists():
        sys.exit(f"이미 키링이 있습니다: {path} (교체는 --rotate)")
    write(Keyring.generate())
    print(f"키링 생성: {path}")
