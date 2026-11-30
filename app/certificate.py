"""Certyfikat HTTPS dla sieci lokalnej.

Wystawca jest jednorazowy: jego klucz znika zaraz po wystawieniu certyfikatu, a on sam może poświadczać tylko
ten komputer i adresy prywatne. Dlatego zaufanie mu nie pozwala nikomu podszyć się pod inne strony.
"""
import ipaddress
import os
import re
import secrets
import shutil
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from . import db

DAYS = 800  # systemy Apple nie przyjmują certyfikatów dłuższych niż 825 dni
PRIVATE = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")]


def folder() -> Path:
    return db.db_path().parent / "https"


def issuer_file() -> Path:
    return folder() / "magazyn-zaufany.crt"


def server_file() -> Path:
    return folder() / "serwer.crt"


def key_file() -> Path:
    return folder() / "serwer.key"


def lan_address() -> str | None:
    """Adres tego komputera w sieci lokalnej. Nic nie jest wysyłane."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return None


def local_name() -> str:
    """Nazwa komputera w sieci, np. biuro.local."""
    name = re.sub(r"[^a-z0-9-]", "-", socket.gethostname().split(".")[0].lower()).strip("-")[:60]
    return f"{name or 'magazyn'}.local"


def _is_private(address: str | None) -> bool:
    return bool(address) and any(ipaddress.ip_address(address) in network for network in PRIVATE)


def create() -> None:
    """Nowy wystawca i certyfikat serwera. Poprzednie przestają działać."""
    now = datetime.now(timezone.utc)
    start, end = now - timedelta(hours=1), now + timedelta(days=DAYS)
    names = ["localhost", local_name()]
    addresses = ["127.0.0.1"]
    if _is_private(address := lan_address()) and address not in addresses:
        addresses.append(address)

    issuer_key = ec.generate_private_key(ec.SECP256R1())
    issuer_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Magazyn zbożowy {now:%Y-%m-%d} {secrets.token_hex(3)}")])
    issuer = (
        x509.CertificateBuilder().subject_name(issuer_name).issuer_name(issuer_name)
        .public_key(issuer_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(start).not_valid_after(end)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=False, content_commitment=False, key_encipherment=False, data_encipherment=False,
            key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.NameConstraints(
            permitted_subtrees=[*(x509.DNSName(n) for n in names), *(x509.IPAddress(n) for n in PRIVATE)],
            excluded_subtrees=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(issuer_key.public_key()), critical=False)
        .sign(issuer_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    server = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, local_name())])).issuer_name(issuer_name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(start).not_valid_after(end)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=True, content_commitment=False, key_encipherment=False, data_encipherment=False,
            key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName([
            *(x509.DNSName(n) for n in names), *(x509.IPAddress(ipaddress.ip_address(a)) for a in addresses)]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False)
        .sign(issuer_key, hashes.SHA256())
    )
    # klucz wystawcy nie jest nigdzie zapisywany
    pem = serialization.Encoding.PEM
    temporary = folder().with_name(f".https-{secrets.token_hex(4)}")
    temporary.mkdir(mode=0o700, parents=True)
    try:
        for name, content in (
            (issuer_file().name, issuer.public_bytes(pem)), (server_file().name, server.public_bytes(pem)),
            (key_file().name, key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())),
        ):
            with os.fdopen(os.open(temporary / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                file.write(content)
        if folder().exists():
            shutil.rmtree(folder())
        os.replace(temporary, folder())
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def info() -> dict | None:
    """Opis działającego certyfikatu albo None, gdy go nie ma lub jest uszkodzony."""
    try:
        server = x509.load_pem_x509_certificate(server_file().read_bytes())
        issuer = x509.load_pem_x509_certificate(issuer_file().read_bytes())
        server.verify_directly_issued_by(issuer)
        key = serialization.load_pem_private_key(key_file().read_bytes(), None)
        if key.public_key() != server.public_key():
            return None
        names = server.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except (OSError, ValueError, TypeError, x509.ExtensionNotFound):
        return None
    except Exception:  # zły podpis
        return None
    left = server.not_valid_after_utc - datetime.now(timezone.utc)
    digest = issuer.fingerprint(hashes.SHA256()).hex().upper()
    return {
        "names": names.get_values_for_type(x509.DNSName),
        "addresses": [str(a) for a in names.get_values_for_type(x509.IPAddress)],
        "until": int(server.not_valid_after_utc.timestamp()), "days": left.days,
        "fingerprint": " ".join(digest[i:i + 4] for i in range(0, len(digest), 4)),
    }


def ensure() -> dict:
    current = info()
    if current is None or current["days"] < 1:
        create()
        current = info()
    return current


def address_changed(current: dict) -> bool:
    address = lan_address()
    return _is_private(address) and address not in current["addresses"]
