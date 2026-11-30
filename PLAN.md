# System zarządzania magazynem zbożowym: plan krok po kroku

Wersja 2.28, 30.11.2026. Prowizoryczna aplikacja. **Stan: wszystkie kroki 1–14 zamknięte.** Zmiany ustaleń są zgłaszane w trakcie budowy.

Wcześniejszy, obszerny plan z monitoringiem (`docs/PLAN-pelny.md`) i szkic (`docs/szkic-magazynu.jpg`) są tylko lokalnie, poza repozytorium.

## Zasada pracy

Robimy **jeden krok naraz**. Krok zaczyna się po wyraźnym „zaczynaj krok N". Po kroku jest pokaz i sprawdzenie. Następny krok nie rusza bez akceptacji.

## Zakres

| Robimy | Na razie pomijamy |
|---|---|
| Stan magazynu | Monitoring: czujniki, kamery |
| Ważenie (masa wpisywana z wyświetlacza) | Automatyczny odczyt wagi |
| Gazowanie i ponowne badanie zboża | |
| Logowanie, praca na kilku komputerach | |
| Kontrakty i rozliczenia | Faktury VAT RR i KSeF |
| Dokumenty: kwit wagowy, PZ, WZ | |
| MCP do danych o kontraktach, zbożu itp. | Dokumentacja projektu |

## Ustalenia

- Budynek ok. 50 × 20 × 6 m: biuro `S` ok. 6 m, hale łącznie 44 m.
- Sekcje: `H1` (wjazd przód i tył), `H2A` (za płytami betonowymi, tylko przód), `H2B` (przód i tył). Waga z przodu, między wjazdem do H1 a H2A.
- Gatunki: pszenica, żyto, owies, pszenżyto. Kolejne dodawane bez zmiany kodu.
- Zboże kupowane od dostawców, po zakupie własne.
- Masa w kg, kwoty w zł.
- Producent wagi nieznany.

## Kroki

| # | Krok | Wynik, który sprawdzasz |
|---|---|---|
| 1 ✔ | Ustalenia (lista niżej) | Zapisane odpowiedzi |
| 2 ✔ | Pusty projekt i pierwsza strona | Strona otwiera się w przeglądarce |
| 3 ✔ | Logowanie i kilka komputerów | Drugi komputer w sieci biura loguje się i widzi to samo |
| 4 ✔ | Magazyn: sekcje, pola, gatunki | Widać H1, H2A, H2B; można dodać gatunek |
| 5 ✔ | Stan: ruchy, przesunięcia, korekty | Stan zgadza się z sumą ruchów, nie schodzi poniżej zera |
| 6 ✔ | Kontrahenci | Można dodać dostawcę i odbiorcę |
| 7 ✔ | Ważenie: przyjęcie i wydanie | Netto liczone z dwóch ważeń, stan się zmienia |
| 8 ✔ | Badanie na wadze, odmowa, gazowanie | Bez dobrego wyniku badania nie da się zamknąć przyjęcia ani zwiększyć stanu |
| 9 ✔ | Kontrakty | Widać realizację kontraktu |
| 10 ✔ | Rozliczenia | Kwota pomniejszona m.in. o gazowanie |
| 11 ✔ | Dokumenty do druku | Kwit, PZ i WZ z poprawnymi danymi |
| 12 ✔ | MCP | Claude odpowiada na pytania o stan i kontrakty |
| 13 ✔ | Asystent na stronie | Odpowiada na pytania o magazyn, na inne odmawia |
| 14 ✔ | Bezpieczeństwo, część 1: kopie bazy i HTTPS | Kopia powstaje codziennie i da się odtworzyć; drugi komputer łączy się przez HTTPS |
| 14 ✔ | Bezpieczeństwo, część 2 (prosta): wylogowanie po bezczynności, nagłówki przeglądarki, ochrona `.env` | Po godzinie bez ruchu trzeba zalogować się ponownie |

## Przyjęcie zboża: badanie i gazowanie

```text
WJAZD NA WAGĘ: ważenie 1 + BADANIE
   |
   +-> OK -> rozładunek -> ważenie 2 -> stan rośnie
   |
   +-> wilgotność > 14% / dużo zanieczyszczeń -> ODMOWA
   |
   +-> robaki -> zjazd z wagi -> GAZOWANIE na pojeździe, pod plandeką
                                    |
                 PONOWNY WJAZD NA WAGĘ: ważenie 1 od nowa + 2. BADANIE
                    |
                    +-> OK -> rozładunek -> ważenie 2 -> stan rośnie
                    +-> źle -> ZWROT do dostawcy
```

Ustalone:

- Gazowanie odbywa się **na pojeździe przykrytym plandeką**, przed rozładunkiem. Zboże z robakami nie trafia do hal, więc nie potrzeba osobnego pola ani blokowania stanu.
- Zły wynik drugiego badania oznacza **zwrot**. Stan magazynu się nie zmienia.
- Za gazowanie **zawsze płaci dostawca** (tak rozumiem „konsument"), także przy zwrocie. Kwota w zł jest wpisywana indywidualnie.
  - Wynik OK: kwota odejmowana od zapłaty za zboże.
  - Zwrot: nie ma od czego odjąć, więc powstaje osobna **należność od dostawcy**.
- Wilgotność **powyżej 14%**: nie przyjmujemy. Dokładnie 14% jest jeszcze dobre.
- Dużo zanieczyszczeń: nie przyjmujemy, ocena **na oko**. System zapisuje tylko decyzję i powód.
- Pojazd czekający na ważenie 2 **nie blokuje wagi**. W tym czasie mogą wjechać następne pojazdy, a ważenia kończą się w dowolnej kolejności.
- Próba jest brana **na wadze**, przy pierwszym ważeniu. Badania w kolejce na razie nie obsługujemy.

Przyjęte propozycje:

- Próg 14% startowo taki sam dla wszystkich gatunków, do zmiany w panelu osobno dla każdego.
- Po gazowaniu ważenie 1 robimy od nowa, bo pojazd zjechał z wagi, a jego masa mogła się zmienić. Pierwsze zostaje w historii.
- Pojazdy czekające na koniec gazowania są na osobnej liście.
- System zapisuje początek gazowania, planowany koniec i osobę odpowiedzialną. Drugiego badania nie można wpisać, dopóki ta osoba nie potwierdzi końca i przewietrzenia. System nie zastępuje pomiaru gazu ani procedury BHP.

## Krok 1: decyzje (przyjęte 30.11.2026)

1. **Technologia.** Python (FastAPI), SQLite, prosta strona WWW.
2. **Gatunki w polach.** Sekcje dzielą się na pola, jedno pole to jeden gatunek.
3. **Wilgotność.** Powyżej 14% odmowa. Do 14% bez potrąceń.
4. **Zanieczyszczenia.** Ocena na oko, przy dużej ilości odmowa. Bez potrąceń.
5. **Ceny.** zł za tonę netto.
6. **Błędy.** Zamkniętego ważenia nie edytujemy, tylko wycofujemy z podaniem powodu.
7. **MCP.** Najpierw odczyt, później ewentualnie szkice do zatwierdzenia w panelu.
8. **Użytkowanie.** Na razie jeden komputer, ale system od początku pod kilka. Dane na jednym komputerze-serwerze w biurze, pozostałe łączą się przeglądarką w sieci lokalnej. Każdy użytkownik ma własne konto.
9. **Gazowanie.** Na pojeździe, pod plandeką. Zły drugi wynik: zwrot. Płaci dostawca.
10. **Kolejność.** Badanie na wadze, przy pierwszym ważeniu.
