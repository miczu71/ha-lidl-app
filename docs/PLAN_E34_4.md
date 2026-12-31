# E34.4 (K4): oferta tygodnia Kauflanda i alerty

Zakres: `ROADMAP_E34_kaufland.md`, sekcja K4. Wydanie: Zakupy 1.18.0. Cel ok. 90 min.

## Rozpoznanie (31.12, bez logowania)
- `https://sklep.kaufland.pl/oferta/aktualny-tydzien.html` (200, ok. 3 MB, publiczna). Sklep wybiera cookie
  `x-aem-variant=PL<numer>`; bez cookie domyślny, nieznany numer daje stronę bez ofert.
- Oferty w JSON-ie w stronie, tablice `"offers":[…]` (kategorie; ta sama oferta bywa w kilku). Pola: `offerId`,
  `klNr` (8 cyfr, ten sam numer co `itemno` na paragonie), `title`, `subtitle`, `dateFrom`, `dateTo`, `price`,
  `formattedPrice`, `discount` (procent, bywa brak), `loyaltyFormattedPrice` (cena z kartą, bywa brak).
- Kod sklepu z paragonów: `tickets.store_code` = `k:<id>`; cookie = `PL<id>` (`k:PL1234` i `k:1234` dają to samo).

## Decyzje
- Źródło publiczne, bez sesji konta. Brak paragonów Kauflanda = nie pytamy.
- Nic nie aktywujemy automatycznie w Kauflandzie (bez opcji; decyzja usera 31.12).
- Pominięte, bo brak działającego źródła: nagrody, dostępność i ceny półkowe poza ofertą.
- Bez nowego ekranu: oferty idą do wyszukiwarki i porannych powiadomień, jak promocje Lidla.

## Wykonawca
Repo `/config/addons/ha-lidl-app`, worktree podany jako `WORKTREE:`, kod `lidl/app/src/lidl`, testy
`lidl/app/tests`. Testy najpierw. Przeczytaj skill `addon-conventions`.

1. Nowy `kaufland_offers.py`: `parse_offers(html: str, item_keys: Mapping[str, Iterable[str]]) -> list[Promotion]`.
   Znajdź każde `"offers":[` i czytaj tablicę `json.JSONDecoder().raw_decode`. `klNr` dopasuj do kluczy
   `item_keys` po `lstrip("0")` z obu stron; każdy pasujący kod `k:` daje `Promotion(art_id=kod)`; bez dopasowania
   pomiń. `title` = tytuł + podtytuł (spacja). `discount`: cena z kartą → `"z kartą 4,99 zł"`; inaczej
   `discount > 0` → `"-16%"`; inaczej pomiń ofertę (to nie promocja). `start`/`end` = `date.fromisoformat`.
   Powtórzone `(offerId, kod)` raz. Pojedynczy zepsuty wpis pomiń; strona bez żadnej tablicy ofert z polem
   `klNr` → `ValueError` (żeby zmiana strony trafiła do logu).
2. `history.py`: `main_kaufland_store(today=None) -> str | None` jak `main_store`, dla `chain='kaufland'`,
   zwraca `PL<id>`; akceptuj tylko wynik pasujący do `PL\d{4}`.
3. `promotions.py`: `PromotionRunner.refresh` dokłada trzecie pobranie, gdy jest sklep Kauflanda (tekst, nie JSON;
   cookie `x-aem-variant`; `User-Agent` jak w `HEADERS`; bez `Accept: application/json`). Błąd = ostrzeżenie i
   pusta lista, jak w `_get`; błąd parsera też. W `active()` klucz powtórzeń obejmuje sieć
   (`chain_of_code(p.art_id)`), tytuł i rabat.
4. `search.py`: trafienie `promo` ma `chain=chain_of_code(pr.art_id)`. Kupony Kauflanda z bieżącej listy też mają
   być w wyszukiwarce z `chain="kaufland"` (dziś `history.coupons_active` je wyklucza; dodaj sieć do wyniku albo
   parametr — Lidlowe zachowanie bez zmian).
5. `notify.py`: nazwa promocji z kodem `k:` dostaje w `compose` i `compose_watched` dopisek ` (Kaufland)`;
   prefiks `compose` to „Zakupy: ” zamiast „Lidl: ”, gdy nie ma kuponów ani zdrapek, a są wyłącznie promocje
   Kauflanda (w trybie próbnym „Zakupy (tryb próbny): ”). W `compose_watched` promocja `k:` także daje „Zakupy: ”.
6. Głęboki link: `send(..., path: str = "")` dokleja `path` do `clickAction` i `url`. `DailyJob._watched` daje
   `path="/kaufland"`, gdy wszystkie pozycje powiadomienia (kupony i promocje) są Kauflanda i nie ma linii
   Biedronki. `web/templates/base.html`: `|\/kaufland` w wyrażeniu głębokiego linku.
7. Wersja 1.18.0 (`lidl/config.yaml`, `lidl/app/pyproject.toml`, tam gdzie `__version__`), `lidl/CHANGELOG.md`,
   `lidl/DOCS.md`.

Seamy testów: `kaufland_offers.parse_offers` (czysta), `History.main_kaufland_store`, `PromotionRunner.refresh`
na atrapie sesji, `search_all`, `compose`/`compose_watched`/`send`, `DailyJob`.

Komendy (w `lidl/app`): `uv run --extra dev pytest -q --basetemp=/dev/shm/pt-$$`,
`uv run --extra dev ruff check .`, `uv run --extra dev ruff format --check .`, `uv run --extra dev mypy src`.

DONE: komendy zielone; w raporcie liczba testów i lista zmienionych asercji w starych testach z powodem.

NIE RÓB: żadnych żądań sieciowych; nie czytaj `~/.secrets` ani `~/dev/kaufland-*`; repo jest publiczne — fikstury
zmyślone (żadnych prawdziwych numerów sklepów usera, kart, kwot z paragonów); nie commituj.

## Po workerze
`verifier` → `simplify` → `code-review` z recenzentami → release 1.18.0 → weryfikacja na żywo (liczba promocji
w logu add-onu, wyszukiwarka 1280 i 390 px) → zamknięcie roadmapy.
