"""개발용 자체 서명 인증서(localhost) 생성. openssl 설치 없이 cryptography 로 만든다.
브라우저 경고 없이 쓰려면 mkcert 로 로컬 CA 를 신뢰시키는 방법을 권장 (README 참고).
운영에서는 Let's Encrypt 등 공인 인증서를 쓴다."""
import datetime as dt
import ipaddress
import os
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

out = Path(__file__).resolve().parent.parent / "certs"
out.mkdir(exist_ok=True)
key = ec.generate_private_key(ec.SECP256R1())
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
now = dt.datetime.now(dt.timezone.utc)
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                    x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .sign(key, hashes.SHA256()))
(out / "dev-key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                                    serialization.PrivateFormat.PKCS8,
                                                    serialization.NoEncryption()))
(out / "dev-cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
try:
    os.chmod(out / "dev-key.pem", 0o600)
except OSError:
    pass
print(f"생성 완료: {out / 'dev-cert.pem'} (30일 유효)")
