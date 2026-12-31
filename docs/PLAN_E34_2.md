# E34.2 (K2): porównanie cen trzech sieci

Zakres: `ROADMAP_E34_kaufland.md`, sekcja K2. Wydanie: Zakupy 1.15.0. Cel ok. 60 min.

## Decyzja: Lidl jako oś, bez migracji
Para to nadal „produkt spoza Lidla → produkt Lidla”. Kody `k:` trafiają do tej samej tabeli `chain_pairs`
(kolumna `b_art_id` = kod produktu Biedronki albo Kauflanda; nazwy nie zmieniam, bo wymagałoby to migracji).
Porównanie grupuje zatwierdzone pary po produkcie Lidla, więc jeden wiersz ma do trzech cen.
Skutek: Biedronka i Kaufland porównują się tylko przez odpowiednik w Lidlu. Schemat bazy bez zmian (v18),
istniejące pary bez zmian.

## Wykonawca (ryzyko: pieniądze → `sonnet-worker`)
Repo `/config/addons/ha-lidl-app`, worktree podany jako `WORKTREE:`, kod `lidl/app/src/lidl`, testy `lidl/app/tests`.
Testy najpierw (tdd). Istniejące testy dwóch sieci mają przejść z zachowaniem kwot; zmiana asercji tylko tam,
gdzie zmienia się kształt danych albo tekst.

- `history.py`:
  - `chain_pending()`: produkty z 365 dni z Biedronki i z Kauflanda bez wiersza w `chain_pairs`.
  - `ean_matches()`: prefiks `b:` i `k:`.
  - `ChainPair` i `chain_pair_*`: bez zmiany kolumn; docstringi mówią o produkcie spoza Lidla.
- `chain_pairs.py`: prompt mówi o produktach z paragonów Biedronki i Kauflanda; do modelu nadal idą tylko nazwy.
- `text.py`: `can_compare` = Lidl i co najmniej jedna z {biedronka, kaufland}. `web/app.py` (błędy 404, warunek
  startu `propose`) korzysta z tej funkcji.
- `web/chains.py`:
  - `proposal_cards`, `decided_rows`, `is_known_product`: produkty obu sieci; każdy wpis ma `chain`
    (z prefiksu `k:` → kaufland, inaczej biedronka) i `chain_label`. Limit `UNPAIRED_LIMIT` łączny.
  - `compare()` (czysta funkcja): jeden `CompareRow` na produkt Lidla. Seria danej sieci = zakupy wszystkich
    zatwierdzonych produktów tej sieci sparowanych z tym produktem Lidla i porównywalnych z nim
    (`_mode(ostatni Lidl, ostatni tego produktu)` nie jest None). Wiersz powstaje, gdy jest Lidl i ≥1 inna sieć.
    `cheaper` = sieć z najniższą medianą; gdy minimum dzieli kilka sieci: `""`, etykieta „Tak samo”, gdy
    wszystkie równe, inaczej nazwy remisujących („Lidl i Biedronka”). `diff_pct` = najdroższa / najtańsza − 1.
    Oszczędność: każdy zakup liczony raz, względem najniższej mediany pozostałych sieci z wiersza, tylko gdy
    niższa od zapłaconej ceny. `no_price`: produkt spoza Lidla, którego nie dało się porównać.
    Pokrycie: produkty spoza Lidla (Biedronka + Kaufland) w parach / wszystkie z 12 miesięcy.
  - Kategoria wiersza: z produktu Lidla, a gdy brak źródła — z pierwszego (wg kodu) sparowanego produktu.
  - Kolumna „Dziś na półce” tylko z produktów `b:` (pierwszy wg kodu, który ma odczyt).
- `web/templates/_chains_body.html`, `chains.html`, `_chains_search.html`: kolumny sieci tylko dla sieci, które
  występują w wierszach (przy samej Biedronce tabela wygląda jak dziś); brak ceny danej sieci w wierszu → „—”;
  nazwy sparowanych produktów pod nazwą Lidla; znacznik `chain-tag--<sieć>` na karcie propozycji
  i przy wierszach „Zatwierdzone” / „Bez odpowiednika”; teksty „Biedronka” zależne od sieci obecnych w bazie,
  podsumowanie „W Lidlu … · w Biedronce … · w Kauflandzie …”.
- `lidl/CHANGELOG.md`, `lidl/DOCS.md`: 1.15.0; wersja w `lidl/config.yaml`, `lidl/app/pyproject.toml`
  i tam, gdzie `__version__`.

Seamy testów: `compare()`, `History.chain_pending/ean_matches`, `chain_pairs.propose` na atrapie modelu,
strona `/sieci` przez `TestClient`.

Przypadki do testów `compare()`: trzy sieci w jednym wierszu (każdy zakup liczony raz), sam Kaufland + Lidl,
dwa produkty Biedronki pod jednym produktem Lidla, produkt Kauflanda nieporównywalny (ważony vs sztuki) obok
porównywalnej Biedronki, remis dwóch z trzech.

Komendy (w `lidl/app`): `uv run --extra dev pytest -q --basetemp=/dev/shm/pt-$$`,
`uv run --extra dev ruff check .`, `uv run --extra dev ruff format --check .`, `uv run --extra dev mypy src`.

DONE: komendy zielone; w raporcie liczba testów i lista zmienionych asercji w starych testach z powodem.

NIE RÓB: nie zmieniaj schematu bazy, `shelf_prices.py`, kuponów, promocji; żadnych prawdziwych danych z paragonów
(także wag i kwot); nie czytaj `~/.secrets` ani `~/dev/kaufland-*`; nie commituj.

## Po workerze
`verifier` (model sonnet) → `simplify` → `code-review` + recenzenci → `release` 1.15.0 → `/sieci` przez Ingress
(1280 i 390 px, konsola).

## Rollback
Revert commita i wydanie poprawki albo backup add-onu i poprzedni tag. Baza bez migracji.
