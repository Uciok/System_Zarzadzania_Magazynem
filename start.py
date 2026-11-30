"""Uruchamia system.

W sieci lokalnej działa tylko HTTPS. Zwykłe HTTP działa wyłącznie na tym komputerze, więc nic nie idzie siecią bez szyfrowania.

  start.py                    cała sieć lokalna
  start.py --lokalnie         tylko ten komputer
  start.py --nowy-certyfikat  nowy certyfikat (np. po zmianie adresu komputera), potem zwykły start
"""
import asyncio
import contextlib
import signal
import sys

import uvicorn

from app import backups, certificate, db

HTTP_PORT, HTTPS_PORT = 8000, 8443


class Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):
        yield  # sygnały obsługuje run(), bo serwery są dwa


async def run(local: bool) -> bool:
    common = dict(proxy_headers=False, server_header=False)
    # ten sam program na obu portach, więc baza jest przygotowywana tylko raz
    servers = [Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=HTTP_PORT, **common))]
    if not local:
        servers.append(Server(uvicorn.Config(
            "app.main:app", host="0.0.0.0", port=HTTPS_PORT, lifespan="off",
            ssl_certfile=str(certificate.server_file()), ssl_keyfile=str(certificate.key_file()), **common,
        )))

    def stop(*_):
        for server in servers:
            server.should_exit = True

    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, stop)

    async def serve(server):
        try:
            await server.serve()
        except SystemExit:  # np. zajęty port
            pass
        finally:
            stop()  # oba serwery działają albo żaden

    first = asyncio.create_task(serve(servers[0]))
    while not servers[0].started and not first.done():
        await asyncio.sleep(0.05)
    tasks = [first]
    if not first.done():
        tasks += [asyncio.create_task(serve(s)) for s in servers[1:]]
    await asyncio.gather(*tasks)
    return all(s.started for s in servers)


def main(arguments: list[str]) -> int:
    local = "--lokalnie" in arguments
    if "--nowy-certyfikat" in arguments:
        certificate.create()
    print(f"Ten komputer:      http://localhost:{HTTP_PORT}", flush=True)
    if not local:
        current = certificate.ensure()
        for name in (*current["addresses"], *current["names"]):
            if name not in ("127.0.0.1", "localhost"):
                print(f"Inne komputery:    https://{name}:{HTTPS_PORT}")
        print(f"Certyfikat do zaufania: {certificate.issuer_file()}")
        print(f"Odcisk SHA-256: {current['fingerprint']}")
        if certificate.address_changed(current):
            print("Uwaga: adres tego komputera się zmienił. Uruchom z --nowy-certyfikat i ponów zaufanie na innych komputerach.")
        if current["days"] < 30:
            print(f"Uwaga: certyfikat wygasa za {current['days']} dni. Uruchom z --nowy-certyfikat.")
        sys.stdout.flush()
    if db.db_path().is_file():
        backups.tick()  # kopia sprzed ewentualnej przebudowy bazy przez nową wersję programu
    db.init()
    watcher = backups.Watcher()
    watcher.start()
    try:
        return 0 if asyncio.run(run(local)) else 1
    finally:
        watcher.stop()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
