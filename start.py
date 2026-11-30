"""Uruchamia system. Domyślnie dla całej sieci lokalnej, z --lokalnie tylko na tym komputerze."""
import socket
import sys

import uvicorn

PORT = 8000


def lan_address():
    """Adres tego komputera w sieci lokalnej. Nic nie jest wysyłane."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return None


if __name__ == "__main__":
    local = "--lokalnie" in sys.argv
    print(f"Ten komputer:      http://localhost:{PORT}", flush=True)
    if not local:
        address = lan_address()
        print(f"Inne komputery:    http://{address}:{PORT}" if address else "Brak połączenia z siecią lokalną.", flush=True)
    uvicorn.run("app.main:app", host="127.0.0.1" if local else "0.0.0.0", port=PORT)
