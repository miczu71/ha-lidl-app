# E34.1 (K1): konto Kaufland, import, Budżet

Zakres: `ROADMAP_E34_kaufland.md`, sekcja K1. Wydanie: Budżet 0.89.0, potem Zakupy 1.14.0. Cel ok. 100 min.

## Fakty z paragonu (K0b)
- Lista paragonów oddaje pełne paragony (brak osobnego szczegółu); kwoty w groszach.
- `positions[].total` = zapłacone **po** rabacie; ważone mają `quantity = 1.0`, `quantityUnit = "KG"`.
- Waga i kwota przed rabatem są tylko w `receiptText` (base64): linia `<nazwa> 1,250 KG 10,00 C` albo dwie linie
  (nazwa, potem `0,500 KG 12,50 C`). Nagłówki działów to linie tekstu bez kwoty nad pozycjami.
- `receiptText`, `cardNumber`, `receiptBarcode` nie mogą trafić do bazy (surowa kopia) ani do logów.

## Kroki
1. **Budżet** (sam, <5 edycji): `lidl_link.CHAIN_PATTERNS["kaufland"]`, `static/stores/kaufland.svg` (favicon
   oficjalnej strony) + `SOURCES.md`, testy `test_lidl_link.py`, `test_store_logos.py`, CHANGELOG, wersja.
2. **Zakupy, rdzeń** (ryzyko → `sonnet-worker`): klient, parser, konto, usługa, sync.
3. **Zakupy, panel** (ten sam worker, po rdzeniu): logowanie, etykiety, filtry, paragon, mapa, nazwa „Zakupy”.
4. `verifier` → `simplify` → `code-review` → `release`; na żywo: logowanie robi user, liczba paragonów = aplikacja.

Migracji bazy brak (kolumna `tickets.chain` już przyjmuje dowolną sieć), więc kopia `.pre-kaufland` niepotrzebna.

## Wykonawca
Repo `/config/addons/ha-lidl-app`, kod `lidl/app/src/lidl`, testy `lidl/app/tests`. Testy najpierw (tdd).

Pliki i zmiana:
- `client/kaufland.py` (nowy, wzór `client/biedronka.py`, ten sam sposób mapowania błędów na wyjątki):
  stałe i przepływ z `/home/claude/dev/kaufland-spike/vendor/kaufland-cli/src/kaufland_cli/{config,auth,receipts}.py`
  i `/home/claude/dev/kaufland-spike/spike.py`; PKCE (`auth.generate_pkce`), adres `com.kaufland.kaufland://…`
  albo sam kod; refresh token rotuje → zapis po każdym odświeżeniu; odświeżanie z `exp` JWT (gdy jest) i po 401;
  `user_id` = `sub` z userinfo (raz na instancję); `transactions()` = wszystkie strony (`start`, `limit=50`),
  z bezpiecznikiem liczby stron; `app-version` `6.23.1`. Nie logować tokenów, adresów z `code=`, treści odpowiedzi.
- `receipt_kaufland.py` (nowy, wzór `receipt_biedronka.py`): `parse_kaufland(receipt) -> ParsedReceipt`;
  `art_id` = `k:<gtin>` albo `k:<nazwa małymi>`; `total` = kwota przed rabatem, `discount` ujemny
  (`total + discount` = zapłacone); sztuki: brutto `unitPrice*quantity`, gdy większe od `total`; ważone: waga i brutto
  z `receiptText`, bez niego waga `total/unitPrice`, rabat 0; `promo` = opisy z `promotions[].desc` tylko przy
  pozycji z rabatem; „kaucj” w nazwie → kaucja jak w Biedronce; `refundPositions` z ujemną ilością i kwotą;
  `store` = code `store.id`, name, address `street`, locality `city`; `purchased_at` = `timestamp[:19]`.
  `sanitize_kaufland(receipt)`: kopia do bazy tylko z dozwolonych pól (bez `receiptText`, `fiscalReceiptText`,
  `cardNumber`, `receiptBarcode`) plus `bonusPoints` i `departments` = {nazwa pozycji: nagłówek działu z wydruku}.
  Test z oczyszczonym, **zmyślonym** paragonem w tym samym kształcie (w repo żadnych prawdziwych danych, numerów,
  adresów; wydruk w teście budowany ze stringów i kodowany base64 w teście).
- `accounts.py`: `CHAINS` + "kaufland". `service.py`: gałąź Kaufland wszędzie, gdzie dziś jest
  `if biedronka … else lidl` (login, kod, `_api`, `check`, `tickets`, `ticket`, `_lidl_api` → `not_supported`);
  `tickets(slug, 0)` pobiera całość i pamięta paragony per konto, offset ≥1 → `http_400`; `ticket()` z pamięci,
  po braku ponowne pobranie, dalej brak → `http_404`; id w bazie `k:<id>`; wiersz listy jak `_biedronka_tickets`
  plus `storeCode` i `savings`.
- `sync.py`: parser i kopia surowa per sieć; kraje dodatkowe tylko Lidl.
- `text.py`: `CHAIN_LABELS`, `CHAIN_WHERE` ("w Kauflandzie"), kolejność lidl, biedronka, kaufland.
  `web/receipts.py::chain_where`: kilka sieci bez filtra → zdanie z sieci obecnych w bazie
  ("w Lidlu, Biedronce i Kauflandzie", "w Lidlu i Kauflandzie").
- `search.py`: sieć produktu z prefiksu (`k:` → kaufland), `ean_of` przyjmuje `k:`.
- `catalog.py`: `k:<EAN>` obsłużone jak `b:<EAN>`, `k:<nazwa>` pomijane bez błędu.
- `history.py`: `biedronka_stores_without_geo` i `_store_geo` w `store_stats` obejmują Kaufland (parametr sieci);
  `chain_price_rows`, `chain_pairs`, `web/chains.py`: **bez zmian** (to K2), ale strona `/sieci` i jej podzakładka
  mają się pojawiać tylko, gdy są Lidl i Biedronka (dziś warunek `len(has_chains()) >= 2`).
- `geo.py`: geokodowanie adresów także dla Kauflanda.
- `budget_feed.py`: prompt „(Lidl, Biedronka lub Kaufland)”; test, że `receipts.json` ma `chain: kaufland`.
- `web/app.py`, `web/templates/{index,login,base,rhythm,receipt}.html`: wybór „Kaufland” przy dodawaniu konta,
  etykiety bez założenia „nie-biedronka = Lidl”, ekran logowania z gałęzią Kaufland (`.chain-kaufland`, teksty wg
  `docs/DESIGN.md` § Kaufland i kroków z `login.html`: F12 → Network → odpowiedź 302 → `Location` zaczyna się od
  `com.kaufland.kaufland://`; można logować się przez Google), nazwa w pasku „Zakupy”, `config.yaml`
  `panel_title`/`name` jeśli dziś wymieniają sieci; mapa w Rytmie: kolor Kauflanda; paragon Kauflanda: pozycje pod
  nagłówkami działów, rabat zielony pod pozycją (już jest), punkty XTRA przy kwocie.
- `THIRD_PARTY_NOTICES.md`: kaufland-cli (MIT, Copyright (c) 2026 Ivan Romanko, pełna treść licencji).
- `lidl/CHANGELOG.md` (1.14.0), `lidl/DOCS.md`, `README.md`: Kaufland; wersja 1.14.0 w `lidl/config.yaml`,
  `lidl/app/pyproject.toml` i tam, gdzie `__version__`.

Komenda testów (w `lidl/app`): `uv run pytest -q`, `uv run ruff check`, `uv run mypy`.

DONE: testy, ruff i mypy zielone; wszystkie miejsca z `grep -rn biedronka` przejrzane pod kątem trzeciej sieci
(w raporcie lista pominiętych z powodem); w repo brak prawdziwych danych z paragonu.

NIE RÓB: nie czytaj `~/dev/kaufland-spike/data/` ani `~/dev/kaufland-design-refs`; nie uruchamiaj `spike.py`;
żadnych żądań do serwerów Kauflanda; nie zmieniaj porównania sieci, kuponów, promocji; nie commituj.

Seamy testów: parser (czysta funkcja), klient na atrapie sesji (jak `test_biedronka_client.py`), usługa i sync
na atrapie API, panel przez `TestClient` (login, filtr `?siec=kaufland`, paragon).

## Rollback
Budżet: revert commita i wydanie poprawki. Zakupy: backup add-onu, poprzedni tag; konto Kaufland usuwa się
w panelu.
