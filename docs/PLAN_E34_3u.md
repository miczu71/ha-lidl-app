# E34 K3u: kupony według sklepów (zaakceptowane 2026-12-31)

Cel: u góry ekranu „Kupony” sklepy, niżej tylko ewentualny podział na osoby. Cel czasowy: ok. 45 min z wydaniem.

## Układ
- Podmenu działu „Kupony”: Lidl (`/kupony`), Biedronka (`/biedronka`, bez zmian), Kaufland (nowa trasa,
  widoczna tylko z połączonym kontem Kauflanda). Menu: `web/templates/base.html` (`menu_depts`).
- `/kupony`: tylko konta Lidla (zakładki osób jak dziś) + Nagrody, Efekt kuponów, Kupowane regularnie.
  Sprawdzić, czy `effect_view` / `coupon_candidates` nie liczą kuponów Kauflanda; „Efekt” ma być tylko Lidla.
  Tekst wstępny bez zdania o Kauflandzie.
- Strona Kauflanda: tylko konta Kauflanda; jedno konto = lista otwarta bez zakładek, z linią
  „<nazwa> · aktywne X z Y”; od dwóch kont zakładki osób. Odświeżanie htmx i przycisk „Aktywuj” jak dziś,
  powrót po aktywacji na stronę Kauflanda (`activate_coupon` przekierowuje dziś na `/kupony`).
- Konto Biedronki nie ma karty kuponów (znika „brak kuponów”). Nazwy osób bez dopisku sieci.

## Styl Kauflanda (`docs/DESIGN.md` „Kaufland”, zakres `.chain-kaufland`)
- Każdy kupon to karta: niebieska plakietka rabatu (`--kl-offer`, biały tekst), tytuł, linia terminu
  („Tylko dzisiaj” w `--kl-today`, gdy kończy się dziś; „· kupujesz”), na dole przycisk obrysowy „Aktywuj”
  na całą szerokość albo zielony napis z ptaszkiem na szarym tle; „Nie udało się” jak `.status--err`.
- Czerwony akcent: wybrany przycisk sklepu i treść strony. Menu działów i nieaktywne przyciski sklepów niebieskie.
- Bez logo, fontów i (na razie) zdjęć produktów; sprawdzić i tylko zgłosić, czy API daje adres zdjęcia.

## Wykonawca
Sesja główna, TDD (testy tras i kart: sieć strony, brak karty Biedronki, przekierowanie po aktywacji, jedno konto
bez zakładek). `pytest -q --basetemp=/dev/shm/pt-e34u/b`, `ruff check .`, `ruff format --check .`, `mypy`.
NIE RÓB: automatycznej aktywacji Kauflanda (user jej nie zatwierdził), aktywacji kuponów na koncie, zmian
w kliencie API Kauflanda. Repo publiczne: fikstury tylko z neutralnymi danymi.

## Wydanie
`simplify` → `code-review` → `release` → weryfikacja na 390 i 1280 px (wtyczka playwright była 31.12 wylogowana
z HA; wtedy render HTML/CSS pobranych przez `secret-run ha -- ha-addon lidl GET …`) i zrzut dla usera.
Rollback: poprzednia wersja 1.16.1 (bez migracji bazy).
