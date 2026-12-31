# E34.3 (K3): kupony Kauflanda — odczyt, dopasowanie, aktywacja przyciskiem

Zakres: `ROADMAP_E34_kaufland.md`, sekcja K3. Wydanie: Zakupy 1.16.0. Cel ok. 90 min.

## Rozpoznanie (31.12, unieważnia wniosek K0b o 401/403)
Sprawdzone statycznie w APK 6.23.1 i odczytem na koncie (bez aktywacji).

- Host `https://app.kaufland.net/`, ten sam token cidaas. Nagłówki: `Authorization: Bearer`,
  `app-platform: Android`, `app-version: 6.23.1`, `countryCode: PL`.
- `GET kapp/api/v2/loyalty/coupons` → `{"storeCoupons": {"coupons": [...]}, "marketplaceCoupons": ..., ...}`.
  Bierzemy tylko `storeCoupons.coupons`. Pola: `gcn` (id), `name`, `facevalueType` (`BONUSBUY`, `PERCENT`,
  `CURRENCY`), `facevalue` (przy `CURRENCY` grosze, przy `PERCENT` procent), `bbyFixedPrice` (grosze albo null),
  `bbyCountToBuy`, `bbyCountForFree`, `startDate`/`endDate` (ISO bez strefy, UTC), `status`, `buttonActive`,
  `isPreview`, `loyaltyPoints`, `exchangeRuleNumber` (bywa null), `productImage` (URL).
- `status`: 1 i 2 = aktywny, 0 = nieaktywny (z aplikacji: `GenericItemMapper.mapStatusToActivation`),
  3 = kupon zablokowany / wykorzystany.
- **`loyaltyPoints > 0` = kupon kosztuje punkty.** Takich nie pokazujemy i nigdy nie aktywujemy. Kupony z
  `v4/loyalty/products` wszystkie kosztują punkty, więc tego adresu nie używamy.
- Kupony nie mają kodów artykułów. Nazwa pliku `productImage` często niesie 8-cyfrowy numer artykułu, ten sam co
  `itemno` pozycji paragonu (potwierdzone na 1 pozycji z 8; reszta nie miała kuponu).
- Aktywacja: `POST kapp/api/v1/loyalty/coupon/modify`, JSON
  `{"Country":"PL","Events":[{"Gcn":g,"EventType":0,"Timestamp":"yyyy-MM-ddTHH:mm:ss.SSSZ (UTC)",
  "RedemptionPoint":"","ExchangeRuleNumber":x}]}`; `ExchangeRuleNumber` pomijany, gdy null. Nie sprawdzone na
  żywo (to checkpoint usera).

## Decyzje
- Kupony Kauflanda wchodzą w istniejący tor (`coupons.py`, tabela `coupons`) przez adapter, który zwraca
  payload w kształcie Lidla; `CouponRunner` zostaje.
- **W 1.16.0 aktywacja tylko przyciskiem**, także przy włączonej opcji `auto_activate` (ta dotyczy Lidla).
  Automat za osobną opcją dopiero po checkpoincie.
- Kaufland nie wchodzi do porannego powiadomienia o kuponach ani do oceny „którą kartę zeskanować”.
- Dopasowanie: `itemno` z paragonu = numer z `productImage`. Bez dopasowania po nazwie.
- `itemno` nie był zapisywany: dopisujemy go do kopii paragonu, a migracja v19 pobiera paragony Kauflanda ponownie.

## Wykonawca (ryzyko: punkty lojalnościowe, sesja konta → `sonnet-worker`)
Repo `/config/addons/ha-lidl-app`, worktree podany jako `WORKTREE:`, kod `lidl/app/src/lidl`, testy
`lidl/app/tests`. Testy najpierw (tdd). Przeczytaj skill `addon-conventions`.

- `client/kaufland.py`: `KauflandApi.coupons()` i `KauflandApi.activate_coupon(gcn, exchange_rule_number)`
  (POST; to samo mapowanie błędów co `_get`, w tym jedno odświeżenie tokenu po 401). Ponowienie po 401 nie może
  wysłać żądania więcej niż dwa razy.
- Nowy `kaufland_coupons.py` (czyste funkcje): payload API + mapa `itemno → kody k:` + `now` → payload w kształcie
  `parse_coupons` (`sections[0].name = "AllStores"`; `id` i `promotionId` = `gcn`; `discount.title`;
  `validity.start/end` z `Z`; `articleIds`; `isActivated`; `channels ["Store"]`). Pomija: `loyaltyPoints > 0`,
  `status == 3`, nieaktywne z `buttonActive false` i startem w przeszłości. Brak `storeCoupons.coupons` albo zły
  typ → `LidlPlusError("bad_shape")`, żeby nie zarchiwizować całej listy po zmianie API. Opis rabatu:
  `CURRENCY` „-10 zł”, `PERCENT` „-50%”, `bbyCountForFree > 0` „1+1 gratis” (kupione − gratis + gratis),
  `bbyFixedPrice` „16,90 zł” (przez istniejące formatery kwot), inaczej "".
- `service.py`: `promotions(slug)` i `activate(slug, coupon_id)` rozgałęziają się dla `KauflandApi`.
  `activate` czyta listę tuż przed wysłaniem i odmawia (`LidlPlusError`), gdy kuponu nie ma, kosztuje punkty albo
  nie ma `buttonActive`; po POST czyta listę jeszcze raz i uznaje sukces tylko przy `status` 1 lub 2. Mapę
  `itemno` dostaje jako funkcję z `History` (ustawianą w `web/app.py`).
- `history.py`: `kaufland_item_keys()` (z `ticket_raw` paragonów Kauflanda); migracja v18 → v19 (wzór
  `_migrate_v17`, kopia `.pre-kaufland-itemno`). Skuteczność kuponów (`activated_coupons`/`coupon_effect`) nie
  liczy kont Kauflanda (pozycje Kauflanda nie mają pola kuponu, więc każdy wyszedłby jako niewykorzystany).
- `receipt_kaufland.py`: `itemno` w `_POSITION_KEYS`.
- `coupons.py`: `CouponRunner.run(..., auto: bool = True)`; `auto=False` = pobierz i zapisz, nic nie wybieraj
  ani nie aktywuj. Docstring modułu uzupełniony o Kauflanda.
- `daily.py`: po kuponach Lidla dla połączonych kont Kauflanda `run(slug, dry_run=..., auto=False)`; błąd jednego
  konta do dziennika, reszta idzie dalej; wynik poza `results` (bez powiadomienia i oceny karty). `_watched`
  dostaje nazwy wszystkich tych kont (kupon Kauflanda na obserwowany produkt nie może dać `KeyError`).
  Istniejące wywołania dla Lidla bez zmian.
- `web/app.py`, `web/products.py`, `templates/coupons.html`, `_coupons_accounts.html`: karta konta Kauflanda ma
  dopasowane kupony na górze ze znacznikiem „kupujesz”; „wspólny” / „tylko …” liczone tylko w obrębie kont Lidla;
  nazwa karty z siecią (jak w `/konta`). Lead: kupony Lidl Plus add-on aktywuje sam (jak dziś), kupony Kauflanda
  aktywuje się przyciskiem. Przycisk Kauflanda działa jak Lidlowy (ten sam POST). Konta Biedronki bez zmian.
- `lidl/CHANGELOG.md` (1.16.0, w tym zaległa linia: znacznik sieci w `/sieci` nie łamie się), `lidl/DOCS.md`;
  wersja w `lidl/config.yaml`, `lidl/app/pyproject.toml` i tam, gdzie `__version__`.

Seamy testów: adapter (czysta funkcja), `KauflandApi` na atrapie sesji jak w istniejących testach klienta,
`service.activate` na atrapie API (odmowa przy punktach; POST bez potwierdzenia = błąd), `CouponRunner.run` z
`auto=False`, migracja v19, `/kupony` przez `TestClient`, `DailyJob` (Kaufland bez powiadomienia i bez aktywacji
przy `dry_run=False`).

Komendy (w `lidl/app`): `uv run --extra dev pytest -q --basetemp=/dev/shm/pt-$$`,
`uv run --extra dev ruff check .`, `uv run --extra dev ruff format --check .`, `uv run --extra dev mypy src`.

DONE: komendy zielone; w raporcie liczba testów i lista zmienionych asercji w starych testach z powodem.

NIE RÓB: żadnych żądań sieciowych do Kauflanda ani Lidla; nie czytaj `~/.secrets` ani `~/dev/kaufland-*`;
repo jest publiczne — fikstury zmyślone (żadnych prawdziwych numerów kart, kwot ani wag z paragonów); nie commituj.

## Po workerze
`verifier` (model sonnet) → `simplify` → `code-review` z recenzentami → release 1.16.0 → weryfikacja na żywo
(1280 i 390 px) → **checkpoint usera: aktywacja jednego kuponu z panelu i sprawdzenie w aplikacji Kaufland**.
