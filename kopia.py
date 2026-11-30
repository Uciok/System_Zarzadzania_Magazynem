"""Kopie bazy z wiersza poleceń.

  kopia.py teraz                    zrób kopię
  kopia.py ustaw                    wybierz drugie miejsce i hasło do szyfrowanych kopii
  kopia.py lista                    pokaż kopie
  kopia.py rozpakuj PLIK CEL        odszyfruj kopię do nowego pliku, bez ruszania bazy
  kopia.py przywroc PLIK            zastąp bazę kopią (aplikacja musi być wyłączona)
"""
import getpass
import socket
import sys
from datetime import datetime
from pathlib import Path

from app import backups
from app.errors import UserError
from start import HTTP_PORT, HTTPS_PORT


def app_is_running() -> bool:
    for port in (HTTP_PORT, HTTPS_PORT):
        with socket.socket() as s:
            s.settimeout(1)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
    return False


def password_for(path: Path) -> str | None:
    with path.open("rb") as file:
        encrypted = file.read(len(backups.MAGIC)) == backups.MAGIC
    return getpass.getpass("Hasło do kopii: ") if encrypted else None


def main(arguments: list[str]) -> int:
    try:
        match arguments:
            case ["teraz"]:
                backups.now()
                print("Kopia zrobiona.")
            case ["ustaw"]:
                target = input("Folder na szyfrowane kopie (np. na pendrivie): ")
                backups.configure(target, getpass.getpass("Hasło do kopii: "), getpass.getpass("Powtórz hasło: "))
                backups.now()
                print("Ustawione, pierwsza szyfrowana kopia zrobiona. Bez hasła nie da się jej odczytać: zapisz je w bezpiecznym miejscu.")
            case ["lista"]:
                status = backups.status()
                for path in [*status["local"], *status["remote"]]:
                    print(f"{datetime.fromtimestamp(backups.taken_at(path)):%d.%m.%Y %H:%M}  {path}")
                for problem in status["problems"]:
                    print("Uwaga:", problem)
            case ["rozpakuj", source, target]:
                backups.unpack(Path(source), Path(target), password_for(Path(source)))
                print("Odczytana i sprawdzona:", target)
            case ["przywroc", source]:
                if app_is_running():
                    raise UserError("Aplikacja działa. Najpierw ją wyłącz.")
                password = password_for(Path(source))
                if input("Baza zostanie zastąpiona tą kopią. Wpisz TAK: ") != "TAK":
                    print("Nic nie zmieniono.")
                    return 1
                previous = backups.restore(Path(source), password)
                print("Baza przywrócona." + (f" Poprzednia: {previous}" if previous else ""))
            case _:
                print(__doc__)
                return 2
    except (UserError, OSError) as error:
        print("Błąd:", error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
