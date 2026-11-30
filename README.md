# System Zarządzania Magazynem

Prowizoryczna aplikacja do magazynu zbożowego: stan zboża, ważenie, kontrakty, rozliczenia i dokumenty. Powstała krok po kroku według [PLAN.md](PLAN.md).

## Stan prac

Gotowe:

- logowanie i konta (administrator, pracownik),
- praca na kilku komputerach w sieci lokalnej,
- sekcje magazynu, pola i gatunki zboża,
- stan w kilogramach: ruchy, przesunięcia, korekty,
- kontrahenci: dostawcy, odbiorcy albo jedno i drugie; przy próbie dodania istniejącego podpowiedź,
- ważenie przy przyjęciu i wydaniu (masa wpisywana z wyświetlacza),
- badanie zboża, odmowa przyjęcia, gazowanie i zwrot,
- kontrakty zakupu i sprzedaży z realizacją,
- rozliczenia i ewidencja płatności (bez VAT i faktur),
- dokumenty do druku: kwit wagowy, PZ, WZ,
- MCP: Claude odpowiada na pytania o dane, tylko odczyt,
- asystent na stronie: odpowiada tylko na pytania o magazyn, tylko odczyt,
- codzienne kopie bazy, także szyfrowane w drugim miejscu,
- HTTPS w sieci lokalnej.

## Technologia

Python, FastAPI, SQLite i strony HTML renderowane na serwerze (Jinja2). Projekt jest rozwijany i testowany na Pythonie 3.13.

## Instalacja

macOS i Linux:

```bash
git clone https://github.com/Uciok/System_Zarzadzania_Magazynem.git
cd System_Zarzadzania_Magazynem
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

W systemie Windows zamiast `.venv/bin/` użyj `.venv\Scripts\`.

## Uruchomienie

Dla całej sieci lokalnej:

```bash
.venv/bin/python start.py
```

Tylko na tym komputerze:

```bash
.venv/bin/python start.py --lokalnie
```

Program wypisze adresy, pod którymi działa. Na komputerze-serwerze jest to http://localhost:8000, a na innych `https://<adres>:8443`. Zwykłe HTTP nie jest widoczne w sieci.

Przy pierwszym uruchomieniu załóż konto administratora. Można to zrobić tylko na komputerze-serwerze. Pozostałe konta administrator dodaje w zakładce „Konta".

## Dane

Baza powstaje w `data/magazyn.db` i nie trafia do repozytorium. Inną lokalizację można wskazać zmienną `MAGAZYN_DB`.

## Kopie bazy

Program sam robi codziennie kopię w `data/kopie` i sprawdza ją po zapisie. Zostaje 30 ostatnich kopii i po jednej z 12 miesięcy. Kopie nie zawierają sesji logowania.

Drugie miejsce, np. pendrive, ustaw raz na komputerze-serwerze:

```bash
.venv/bin/python kopia.py ustaw
```

Kopie w drugim miejscu są szyfrowane hasłem (AES-256). **Bez hasła nie da się ich odczytać**, więc zapisz je poza tym komputerem. Pozostałe polecenia: `teraz`, `lista`, `rozpakuj PLIK CEL` (odczyt bez ruszania bazy) i `przywroc PLIK` (przy wyłączonej aplikacji; poprzednia baza zostaje zachowana). Plik `.env` nie wchodzi do kopii.

## Bezpieczeństwo

Przy pierwszym starcie powstaje certyfikat w `data/https`. Żeby przeglądarka na innym komputerze mu zaufała:

1. Na komputerze-serwerze otwórz zakładkę „Bezpieczeństwo" i pobierz `magazyn-zaufany.crt`.
2. Przenieś plik na pendrivie (nie przez sieć) i porównaj odcisk SHA-256.
3. macOS: otwórz plik w Pęku kluczy i ustaw „Zawsze ufaj". Windows: zainstaluj go w magazynie „Zaufane główne urzędy certyfikacji".

Klucz wystawcy certyfikatu jest usuwany zaraz po użyciu, a sam wystawca jest ograniczony do tego komputera i adresów prywatnych. Po zmianie adresu komputera uruchom `start.py --nowy-certyfikat` i powtórz te kroki. Stały adres w routerze oszczędza tej pracy.

Po godzinie bezczynności trzeba zalogować się ponownie. Plik `.env` ustaw jako czytelny tylko dla siebie (`chmod 600 .env`).

Używaj systemu w zaufanej sieci lokalnej i nie wystawiaj go do internetu.

## MCP (pytania do Claude)

`mcp_server.py` pozwala Claude czytać stan, obrót, ważenia, kontrakty, rozliczenia, ruchy, kontrahentów i dokumenty. Działa na komputerze z bazą, nie otwiera portu w sieci i nie wymaga włączonej aplikacji.

- **Claude Code:** otwórz nową sesję w folderze projektu i zatwierdź serwer `magazyn` z pliku `.mcp.json`. W systemie Windows zmień w nim ścieżkę na `.venv\\Scripts\\python.exe`.
- **Claude Desktop:** dodaj do `claude_desktop_config.json` (Ustawienia, Developer, Edit Config) i uruchom program ponownie. Podaj pełne ścieżki:

```json
{
  "mcpServers": {
    "magazyn": {
      "command": "/ścieżka/do/projektu/.venv/bin/python",
      "args": ["/ścieżka/do/projektu/mcp_server.py"]
    }
  }
}
```

Serwer niczego nie zapisuje: baza jest otwierana tylko do odczytu. Nie udostępnia haseł, sesji, kont, danych firmy, NIP, adresów, telefonów, e-maili, kierowców, uwag ani treści dokumentów. Odpowiedzi na pytania, w tym nazwy kontrahentów, numery pojazdów, ceny i kwoty, trafiają do Claude, czyli do firmy Anthropic. MCP nie sprawdza konta w aplikacji: kto ma dostęp do konta na komputerze-serwerze, widzi też rozliczenia.

## Asystent na stronie

Zakładka „Asystent" łączy się z modelem przez [OpenRouter](https://openrouter.ai). Na komputerze-serwerze utwórz w folderze programu plik `.env` (nie trafia do repozytorium):

```bash
OPENROUTER_API_KEY=
# główny model, nieobowiązkowo, jeśli są zapasowe
OPENROUTER_MODEL=
# modele zapasowe po przecinku
OPENROUTER_FALLBACK_MODELS=
# dzienny limit pytań dla wszystkich, domyślnie 100
ASYSTENT_LIMIT=
```

Na pytania spoza magazynu asystent odmawia. Każde pytanie jest najpierw osobno oceniane, a odpowiedź bez sięgnięcia do danych też zamienia się w odmowę. Dane są czytane tym samym ograniczonym połączeniem co w MCP, a rozliczenia dostaje tylko administrator. Pytania i dane potrzebne do odpowiedzi trafiają do OpenRouter i dostawcy modelu. Program wymaga dostawców, którzy nie zbierają danych. Rozmowy nie są zapisywane, a licznik dziennego limitu zeruje się po ponownym uruchomieniu.

## Testy

```bash
.venv/bin/python -m pytest
```

## Układ plików

| Ścieżka | Zawartość |
|---|---|
| `start.py` | uruchomienie serwera |
| `app/main.py` | aplikacja, logowanie, konta |
| `app/auth.py` | hasła, sesje, uprawnienia |
| `app/db.py` | baza danych i dane początkowe |
| `app/warehouse.py`, `app/warehouse_pages.py` | sekcje, pola, gatunki i ich strony |
| `app/stock.py`, `app/stock_pages.py` | stan, ruchy i ich strony |
| `app/partners.py`, `app/partner_pages.py` | kontrahenci i ich strony |
| `app/weighings.py`, `app/weighing_pages.py` | ważenia i ich strony |
| `app/intake.py` | badanie, gazowanie, zwrot |
| `app/contracts.py`, `app/contract_pages.py` | kontrakty i ich strony |
| `app/settlements.py`, `app/settlement_pages.py` | rozliczenia, płatności i ich strony |
| `app/documents.py`, `app/document_pages.py` | dokumenty, dane firmy i ich strony |
| `app/templates`, `app/static` | szablony stron i wygląd (wspólne znaki: `ui.html`, kolory i pismo: `style.css`) |
| `app/backups.py`, `kopia.py` | kopie bazy i ich odtwarzanie |
| `app/certificate.py`, `app/security_pages.py` | certyfikat HTTPS i strona Bezpieczeństwo |
| `app/reading.py` | odczyt danych dla MCP i asystenta |
| `app/assistant.py`, `app/assistant_pages.py` | asystent i jego strona |
| `mcp_server.py`, `.mcp.json` | odczyt danych przez Claude (MCP) |
| `tests` | testy automatyczne |
