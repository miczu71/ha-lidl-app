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

## Wynik E33.0a (2026-12-15, analiza APK bez konta, tylko odczyt)
**Artefakt:** `pl.com.rossmann.centauros` 5.116.1 (versionCode 17894), bundle APKM z APKMirror, SHA-256
`4fbabc5af84d4096501d7bbdf4f3c217bd610dba527067152d02ce6deb975e92` (pobrany od usera przez Drive); `base.apk`
SHA-256 `2e510c44…6240e`; podpis v2+v3, jeden signer, cert SHA-256 `a3b9b7e8f943547fa09d791cc1a4c4e67ce547c95a516487de4a9471858d9962`
(deklaracja, REA nie weryfikuje kryptograficznie; brak referencyjnego odcisku Rossmanna — NIEZWERYFIKOWANE). Pliki w `~/dev/rossmann-apk/` (poza repo).
**Aplikacja:** natywna Android (Kotlin, Hilt, Retrofit; 6× dex; bez Fluttera/RN). Backend `https://api.rossmann.pl` (host z `resources.arsc`),
mikroserwisy w ścieżkach (`sauth/`, `loyalty/`, `orders/`, `coupons/`, `shelves/`, `stocks/`, `basket/`…). Dodatkowo SDK Synerise (śledzenie).
**Logowanie (`sauth/v3`):** `auth/login/client` (+ `/simple-auth`, `/conditional`, `/anonymous`, `/incognito`), `auth/refresh/client`, `my-account/logout`.
Metoda logowania użytkownika (SMS/hasło/kod) jeszcze nieznana.
**Historia zakupów — jest, także stacjonarnych:** `orders/order/grouped-history` (+ `/filters`), `orders/order/offline/{orderId}`,
`orders/order/online/{orderId}`; klasy `orderHistory/…` (`OrderHistoryType`, `Product`, `Discount`, `Payment`, `Savings`, `SavedMoney`),
symbole `getOrderHistoryOfflineDetails`, `getHasMoreTransactions` (stronicowanie). Inne przydatne: `loyalty/api/Club/member`, `loyalty/api/Vouchers`,
`coupons/api/…`, ceny półkowe `shelves/api/v2/Products/{id}/shop/{shopNumber}`, stan `stocks/api/shops/{n}/products/{id}/stock`.
**Niewiadome (decydują o bramce, do E33.0b/E33.0c):** (1) czy pozycje paragonu stacjonarnego mają EAN/kod produktu (pola klasy `Product`);
(2) głębokość historii (≥ ~12 mies.?); (3) metody HTTP, parametry i nagłówki (`Authorization`?); (4) czas życia sesji i odświeżanie;
(5) jak logować się bez przeglądarki (kod SMS/hasło). Następne: E33.0c dekompilacja wybranych klas `orderHistory` (jadx jak przy Biedronce)
albo od razu E33.0b na koncie — przy tym drugim potrzebne logowanie usera.
