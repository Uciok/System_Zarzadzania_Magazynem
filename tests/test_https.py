import http.client
import os
import signal
import socket
import ssl
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from cryptography import x509
from fastapi.testclient import TestClient

from app import auth, certificate
from app.main import app
from test_login import log_in

ROOT = Path(__file__).parent.parent


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_certificate_files():
    current = certificate.ensure()
    assert stat.S_IMODE(certificate.key_file().stat().st_mode) == 0o600
    assert stat.S_IMODE(certificate.folder().stat().st_mode) == 0o700
    assert {p.name for p in certificate.folder().iterdir()} == {"magazyn-zaufany.crt", "serwer.crt", "serwer.key"}
    assert "localhost" in current["names"] and "127.0.0.1" in current["addresses"] and 790 < current["days"] <= 800
    assert certificate.ensure()["fingerprint"] == current["fingerprint"]
    certificate.create()
    assert certificate.info()["fingerprint"] != current["fingerprint"]


def test_issuer_is_limited():
    certificate.create()
    issuer = x509.load_pem_x509_certificate(certificate.issuer_file().read_bytes())
    server = x509.load_pem_x509_certificate(certificate.server_file().read_bytes())
    limits = issuer.extensions.get_extension_for_class(x509.NameConstraints)
    assert limits.critical and limits.value.permitted_subtrees and not server.extensions.get_extension_for_class(
        x509.BasicConstraints).value.ca
    assert certificate.key_file().read_bytes().count(b"PRIVATE KEY") == 2  # jeden klucz, tylko serwera
    assert b"PRIVATE" not in certificate.issuer_file().read_bytes() + certificate.server_file().read_bytes()


@pytest.mark.parametrize("name", ["serwer.crt", "serwer.key", "magazyn-zaufany.crt"])
def test_broken_files_are_replaced(name):
    first = certificate.ensure()
    (certificate.folder() / name).write_text("zepsute")
    assert certificate.info() is None
    assert certificate.ensure()["fingerprint"] != first["fingerprint"]


def test_address_change(monkeypatch):
    monkeypatch.setattr(certificate, "lan_address", lambda: "192.168.5.5")
    current = certificate.ensure()
    assert "192.168.5.5" in current["addresses"] and not certificate.address_changed(current)
    monkeypatch.setattr(certificate, "lan_address", lambda: "192.168.5.6")
    assert certificate.address_changed(current)
    for address in (None, "8.8.8.8"):
        monkeypatch.setattr(certificate, "lan_address", lambda: address)
        certificate.create()
        assert certificate.info()["addresses"] == ["127.0.0.1"] and not certificate.address_changed(certificate.info())


def test_secure_cookie(server):
    client = TestClient(app, base_url="https://192.168.1.10:8443", client=("192.168.1.30", 5), follow_redirects=False)
    header = log_in(client).headers["set-cookie"]
    assert header.startswith("__Host-magazyn=") and "Secure" in header and "HttpOnly" in header and "samesite=strict" in header.lower()
    assert client.get("/").status_code == 200
    token = client.cookies["__Host-magazyn"]
    plain = TestClient(app, base_url="http://192.168.1.10:8000", follow_redirects=False)
    plain.cookies.set("__Host-magazyn", token)
    assert plain.get("/").status_code == 303  # bez szyfrowania to ciasteczko się nie liczy
    assert "__Host-magazyn" in client.post("/wyloguj").headers["set-cookie"]
    client.cookies.set(auth.SECURE_COOKIE, token)
    assert client.get("/").status_code == 303


def test_download(server):
    assert server.get("/bezpieczenstwo/certyfikat").status_code == 404
    certificate.ensure()
    response = server.get("/bezpieczenstwo/certyfikat")
    assert response.content.startswith(b"-----BEGIN CERTIFICATE") and b"PRIVATE" not in response.content
    assert certificate.info()["fingerprint"] in server.get("/bezpieczenstwo").text


def test_real_servers(tmp_path):
    """Prawdziwy start: HTTPS z zaufanym certyfikatem, HTTP tylko na tym komputerze."""
    http_port, https_port = free_port(), free_port()
    code = f"import start, sys; start.HTTP_PORT={http_port}; start.HTTPS_PORT={https_port}; sys.exit(start.main([]))"
    env = {**os.environ, "MAGAZYN_DB": str(tmp_path / "live" / "m.db")}
    process = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(150):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", https_port)) == 0:
                    break
            assert process.poll() is None, process.stdout.read()
            time.sleep(0.1)
        issuer = tmp_path / "live" / "https" / "magazyn-zaufany.crt"
        context = ssl.create_default_context(cafile=issuer)
        for host in ("localhost", "127.0.0.1"):
            connection = http.client.HTTPSConnection(host, https_port, context=context, timeout=10)
            connection.request("GET", "/pierwsze-konto")
            assert connection.getresponse().status == 200
            connection.close()
        with pytest.raises(ssl.SSLCertVerificationError):
            http.client.HTTPSConnection("localhost", https_port, timeout=10).request("GET", "/")
        connection = http.client.HTTPConnection("127.0.0.1", http_port, timeout=10)
        connection.request("GET", "/logowanie")
        assert connection.getresponse().status == 303
        connection.close()
        address = certificate.lan_address()
        if address and address != "127.0.0.1":
            with socket.socket() as s:
                s.settimeout(2)
                assert s.connect_ex((address, http_port)) != 0, "HTTP jest widoczne w sieci"
            with socket.create_connection((address, https_port), timeout=5) as s:
                with pytest.raises(ssl.SSLError):
                    old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    old.check_hostname, old.verify_mode = False, ssl.CERT_NONE
                    old.minimum_version = old.maximum_version = ssl.TLSVersion.TLSv1_1
                    old.wrap_socket(s)
        assert list((tmp_path / "live" / "kopie").glob("magazyn-*.db"))
    finally:
        process.send_signal(signal.SIGTERM)
        output = process.communicate(timeout=20)[0].decode()
    assert process.returncode == 0, output
    assert "Traceback" not in output


def test_busy_port_stops_everything(tmp_path):
    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen()
        code = f"import start, sys; start.HTTP_PORT={free_port()}; start.HTTPS_PORT={busy.getsockname()[1]}; sys.exit(start.main([]))"
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=40,
                                env={**os.environ, "MAGAZYN_DB": str(tmp_path / "x" / "m.db")})
    assert result.returncode == 1
