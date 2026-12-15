# E33 Rossmann w Zakupach — plan (wywiad 2026-12-15)

## Decyzje z wywiadu
- Cel teraz: **tylko spike** (E33.0). Dalsze etapy (import, filtr `?siec=`, logo w Budżecie) dopiero po wyniku i decyzji usera.
- Konta: oboje domownicy; spike zaczyna od jednego konta, drugie po bramce.
- Logowanie: robi user ręcznie (przeglądarka/aplikacja), do skryptu trafia tylko token przez `~/.secrets`
  (nigdy nie czytam wartości, uruchomienie przez `secret-run`/`!`).
- Bramka stopu (jak przy Biedronce): historia ≥ ok. 12 mies., pozycje z EAN lub kodem produktu, sesja z odświeżaniem.
  Brak któregokolwiek → stop i raport.

## Uzasadnienie wyboru
Sieć wybrana na podstawie wydatków z Budżetu. Aplikacja Rossmann PL ma historię zakupów;
e-paragon niepotwierdzony — to główne ryzyko spike'a.

## Kroki E33.0
1. **E33.0a rozpoznanie APK** (REA, tylko odczyt, bez konta): pobrać APK Rossmann PL, endpointy, schemat logowania,
   czy jest historia zakupów i pozycje. Wzorzec: `docs/PLAN_E28_0a_apk.md`. Katalog roboczy `~/dev/rossmann-spike`.
2. **E33.0b spike na koncie** (po zgodzie usera na logowanie): tylko GET, skrypt w `~/dev/rossmann-spike`.
   Pomiar: liczba paragonów, głębokość historii, EAN w pozycjach, czas życia i odświeżanie sesji.
3. **Raport** w tym pliku: GO / NO-GO wg bramki + propozycja kolejnych etapów (E33.1 konta+import…).

## Rollback
Spike nie zmienia add-onu ani danych. Cofnięcie = usunięcie `~/dev/rossmann-spike` i tokenu z `~/.secrets`
(wylogowanie urządzeń w aplikacji Rossmann).
