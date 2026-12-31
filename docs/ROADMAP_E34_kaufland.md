# E34: Kaufland w „Zakupach”, z paragonami w Budżecie

## Context

Trzecia sieć w add-onie `ha-lidl-app`, obok Lidla i Biedronki, z paragonami łączonymi z płatnościami w Budżecie.

Decyzje z wywiadu (31.12.2026):
- zakres: **pełna parzystość z Lidlem**;
- konto: na start jedno;
- logowanie na stronie Kauflanda i wklejenie adresu (hasło nie przechodzi przez add-on);
- kupony: najpierw przycisk, automat dopiero po Twoim potwierdzeniu w aplikacji;
- APK pobieram sam;
- Kaufland przed Rossmannem (E33 czeka);
- osobny design Kauflanda z makietami, akceptowany przed kodem ekranów (jak D2 przy Biedronce); nazwa add-onu „Zakupy”.

Sukces: paragon z Kauflandu jest w Zakupach i przy transakcji w Budżecie, a pasujące kupony i oferty
widać obok Lidla i Biedronki.

## Próby wykonane (bez konta, tylko odczyt)

| Próba | Wynik |
|---|---|
| Logowanie PL (`account.kaufland.com/authz-srv/authz`, PKCE, `pl-PL`) | 302 na stronę logowania, działa |
| Paragony (`p.crm-dynamics.schwarz/api/v2/customers/<id>/transactions`) bez tokenu | 401, endpoint istnieje |
| Otwarte klienty | `shinzo13/kaufland-cli` (domyślnie PL, licencja w repo), `BlackDark/kaufland-api`; pola: pozycje, `gtin`, cena, kwota, sklep, rabat |
| Oferta tygodnia `sklep.kaufland.pl/oferta/…` | 200, publiczna, dane z `offerId` w stronie |

Niesprawdzone: czy konto ma paragony i jak głęboko, czy `gtin` jest wypełniony, czy adres po logowaniu da się
skopiować z przeglądarki, API kuponów (otwarte klienty go nie mają, stąd REA).

## Etapy

Każdy etap: `docs/PLAN_E34_<n>.md` (z sekcją Wykonawca) przed kodem, commit, raport, handoff.
Pierwszy krok implementacji: ten plan do `docs/ROADMAP_E34_kaufland.md` i wpis E34 w `docs/ROADMAP.md`.

### K0: spike i bramka (cel ok. 40 min, bez zmian w add-onie)
1. **K0a REA APK** (bez konta): APK z publicznego lustra do nowego katalogu `~/dev/kaufland-apk/`, sprawdzenie
   pakietu, wersji i certyfikatu. Szukam: kupony i aktywacja, gazetki/oferty, sklepy, ceny i dostępność, nagrody,
   scope'y OAuth. Wzorzec: `docs/PLAN_E28_0a_apk.md`. Gdy lustro zablokuje automat, poproszę o plik przez Dysk.
2. **K0b konto** (robisz Ty): skrypt `~/dev/kaufland-spike/spike.py` (klient na wzór `kaufland-cli`) drukuje adres
   logowania, Ty logujesz się na komputerze i wklejasz w terminalu adres `com.kaufland.kaufland://…`.
   Tokeny 0600 w `data/`, na ekran tylko liczby i nazwy pól. Same GET-y (poza wymianą i odświeżeniem tokenu):
   liczba paragonów, zakres dat, % pozycji z `gtin`, lista kuponów, odświeżenie sesji.
3. **Bramka:** GO, gdy jest ≥1 paragon z pozycjami i odświeżanie tokenu działa. Brak paragonów → czekamy na zakup
   ze skanem karty. Kupony niedostępne → parzystość bez K3, mówię to wprost.
   Gdy adresu po logowaniu nie da się wygodnie skopiować, wracam z pytaniem o formularz hasła.

### D: design Kauflanda (po K0, przed ekranami z K1; cel ok. 40 min)
1. **Zrzuty z Twojego telefonu** (robisz Ty): aplikacja Kaufland: paragon, lista paragonów, kupony, oferty.
   Trzymane w `~/dev/kaufland-design-refs`, poza repo (prawa autorskie).
2. Sekcja „Kaufland” w `docs/DESIGN.md` i makiety (konto i logowanie, paragon, kupony, wspólna lista
   z filtrem trzech sieci) skillem `impeccable`, jako Artifact. **Twoja akceptacja przed kodem ekranów.**
3. Po akceptacji zakres stylów `.chain-kaufland` w `app.css`. Backend K1 nie czeka na makiety.

### K1: konto, import, Budżet (wydanie Zakupy 1.14.0 i Budżet, cel ok. 100 min)
Zakupy (`lidl/app/src/lidl/`):
- nowe `client/kaufland.py` i `receipt_kaufland.py` (kwoty w groszach, `refundPositions` ujemne), na wzór
  `client/biedronka.py` i `receipt_biedronka.py`;
- `accounts.py` (`CHAINS`), `service.py`, `sync.py`: trzecia gałąź; dziś część kodu to `if biedronka … else lidl`,
  więc przeglądam każde takie miejsce, żeby Kaufland nie wpadł w ścieżkę Lidla;
- `text.py` (`CHAIN_LABELS`, `CHAIN_WHERE`), logowanie (`login.html`), filtry `?siec=`, styl i logo;
- `budget_feed.py`: prompt kategorii obejmuje Kaufland, `chain` w `receipts.json`;
- nazwa „Zakupy”; kopia `history.db.pre-kaufland`, jeśli potrzebna migracja; test z prawdziwego, oczyszczonego
  paragonu (w repo tylko neutralne dane); notice licencji `kaufland-cli`.

Budżet (`ha-budget-app`): `lidl_link.py` (`CHAIN_PATTERNS["kaufland"] = ("kaufland",)`), `store_logos.py`
z SVG, testy `test_lidl_link.py`, `test_store_logos.py`. Kolejność: najpierw Budżet (stary pomija nieznaną sieć
z ostrzeżeniem, więc nic się nie psuje).

### K2: porównanie cen trzech sieci (cel ok. 60 min, ryzyko: migracja)
`chain_pairs` to dziś pary Biedronka→Lidl (`b_id`, `lidl_id`). Uogólnienie na trzecią sieć w `history.py`,
`chain_pairs.py`, `web/chains.py`; kopia bazy przed migracją, istniejące pary bez zmian, `sonnet-worker`.

### K3: kupony (cel ok. 90 min, tylko gdy K0a znajdzie API)
Odczyt i dopasowanie do kupowanych produktów (`coupons.py`, zakładka „Kupony”), aktywacja **przyciskiem**.
**Twój checkpoint:** jeden kupon aktywowany z panelu sprawdzasz w aplikacji. Po potwierdzeniu automat za opcją
(domyślnie włączany Twoją decyzją).

### K4: oferty, alerty i reszta parzystości (cel ok. 90 min)
Oferta tygodnia z publicznej strony (lub API z K0a) w `promotions.py`/wyszukiwarce, dopasowanie do kupowanych
i obserwowanych, poranne powiadomienie (`daily.py`, `notify.py`). Ceny półkowe, dostępność i nagrody tylko tam,
gdzie K0a pokaże źródło. Listę zrobionych i pominiętych funkcji dostaniesz w raporcie.

Poza zakresem: paragony z zagranicznych Kauflandów, lista zakupów (w Lidlu też jeszcze jej nie ma), drugie konto
(da się dodać później tym samym ekranem).

## Wydania i rollback
- Wydanie po K1, K2, K3 i K4 (każdy daje wartość osobno): `simplify` → `code-review` → `release`, bez dodatkowych
  pytań; aktualizacja z `backup=true`.
- Rollback: backup add-onu i kopia bazy, poprzedni tag; Budżet: revert commita i wydanie poprawki.
  Spike: usunięcie `~/dev/kaufland-*` i wylogowanie urządzeń w Kauflandzie.
- Staję i pytam tylko przy: logowaniu (K0b), zrzutach i akceptacji makiet (D), sprawdzeniu kuponu (K3),
  wyniku bramki NO-GO.

## Ryzyka
- Prywatne API: może się zmienić, a automatyzacja może naruszać regulamin Kauflandu (jak w Lidlu i Biedronce).
- Historia obejmuje tylko zakupy ze skanem karty; przy rzadkich zakupach danych będzie na początku mało,
  więc porównania cen i dopasowania zaczną działać dopiero po kolejnych zakupach.

## Weryfikacja
- K0: liczby ze skryptu i raport GO/NO-GO w roadmapie.
- Każdy etap: testy zmienionych plików, na koniec pełny zestaw raz (`uv run pytest`, `ruff`, `mypy`).
- Na żywo: wersja add-onu, panel przez Ingress 1280 i 390 px (Playwright, zrzut i konsola); K1: liczba paragonów
  zgodna z aplikacją, logo i link przy transakcji w Budżecie (dopasowanie co najmniej jednej dotychczasowej
  płatności, jeśli jest jej paragon).

## Stan

- [x] Wywiad, próby bez konta, plan zatwierdzony (2026-12-31).
- [x] K0a REA APK (wynik: `PLAN_E34_0.md`; API kuponów i ofert jest)
- [x] K0b spike na koncie i bramka: GO; kupony i oferty 403/401/404 — przed K3 i K4 rozpoznać uwierzytelnienie (jadx)
- [x] D design — makiety zaakceptowane (2026-12-31): (Artifact prywatny) (zrzuty w ~/dev/kaufland-design-refs); DESIGN.md i `.chain-kaufland` dodane, trafią na żywo z K1
- [x] K1 konto, import, Budżet — Zakupy 1.14.1 na żywo; dopasowanie w Budżecie czeka na import płatności
  - Budżet 0.89.0 (43d62c1) wydany i zainstalowany, panel bez błędów; dopasowanie Kauflandu i logo do sprawdzenia na żywych paragonach.
  - Zakupy: kod scalony (a200207, `PLAN_E34_1.md`), 990 testów + ruff + mypy zielone, verifier APPROVE; po nim zawężone wykrywanie działów (15 testów parsera i przepływu zielone). Nie wypchnięte.
  - `simplify` (44ba128) i `code-review` z recenzentami (6597147) zrobione 2026-12-31: 993 testy, ruff, mypy zielone.
  - K1-release-b (2026-12-31): dane domowe usunięte z niewypchniętych commitów, pubguard czysty, 993 testy, **Zakupy 1.14.0 wydane i zainstalowane** (backup), panel sprawdzony na 1280 i 390 px.
  - Do zamknięcia K1: logowanie konta Kaufland w panelu (robi user) → liczba paragonów, towar ważony i nazwy działów porównane z aplikacją; sprawdzić, czy w `departments` nie trafiają dane osobowe; dopasowanie i logo w Budżecie.
  - K1-zamknięcie (2026-12-31): konto podłączone (sesja testowa ze spike'a, przeniesiona skryptem na prośbę usera), import działa; liczba paragonów zgodna ze źródłem, pozycje ważone i sumy poprawne. Poprawka 1.14.1: gwiazdka po nazwie gubiła dział (995 testów, migracja v18 pobrała Kaufland ponownie); wszystkie pozycje mają działy, bez danych osobowych.
  - Otwarte po K1: logo i link paragonu w Budżecie pojawią się po imporcie płatności z banku — sprawdzić; porównanie z aplikacją Kaufland przez usera; skryptu spike'a nie uruchamiać (refresh token rotuje).
- [x] K2 porównanie trzech sieci — **Zakupy 1.15.0 wydane i zainstalowane** 2026-12-31 (backup), `PLAN_E34_2.md`
  - Lidl jako oś, bez migracji (kody `k:` w `chain_pairs`): Biedronka i Kaufland porównują się przez odpowiednik w Lidlu. `simplify` (e5d5894) i `code-review` z recenzentami (14394eb); 1013 testów, ruff, mypy zielone; pubguard 0 oflagowanych.
  - Na żywo `/sieci` 1280 i 390 px: konsola bez błędów, strona bez poziomego przewijania (tabela przewija się w swojej ramce), „Bez ceny” z siecią i powodem. Kolumny Kauflanda nie widać, bo nie ma jeszcze zatwierdzonej pary z Kauflandem — jej wygląd sprawdzony tylko testami.
  - Poprawka po weryfikacji (wyjdzie z następnym wydaniem, dopisać do CHANGELOG): znacznik „Biedronka” w kolumnie „Tańsza” łamał się w środku słowa (`.mt .chain-tag`).
  - Znalezione, sprzed K2, poza zakresem: `shelf_prices.py:59` porównuje `b:<EAN>` z wzorcem samych cyfr, więc produkty z par nie trafiają do odczytu cen półkowych; `lidl_art_id` zapisany w parze nie przechodzi przez resolver po zmianie kodu w Lidlu.
  - Niesprawdzone: czy Kaufland zwraca GTIN-14 z wiodącym zerem (`ean_matches` go nie obcina).
- [x] K3 kupony — **Zakupy 1.16.0 i 1.16.1 wydane i zainstalowane** 2026-12-31 (backup), `PLAN_E34_3.md`; migracja v19 na żywo, panel bez błędów w konsoli (1.16.0), układ 390/1280 px po 1.16.1 sprawdzony renderem HTML i CSS z add-onu (wtyczka przeglądarki wylogowana z HA).
  - **Checkpoint zaliczony 2026-12-31:** usera aktywacja z panelu działa (39 kuponów pobranych ręcznie z kontenera, bez aktywacji). Dalej: automat za opcją. Zgłoszenie usera: ekran „Kupony” ma mieć u góry sklepy (Lidl, Biedronka, Kaufland), niżej tylko podział na osoby.
  - Po review bez poprawki: liczba pominiętych (nieczytelnych) kuponów nie trafia do dziennika; brak testów na odrzucenie nietypowego `gcn`, „failed” po błędzie fatalnym i push obserwowanych Lidl + Kaufland.
- [x] K3u kupony według sklepów — **Zakupy 1.17.0 wydane i zainstalowane** 2026-12-31 (backup), `PLAN_E34_3u.md`; 1067 testów, ruff, mypy zielone, pubguard 0 oflagowanych.
  - Na żywo `/kupony` i `/kaufland` 1280 i 390 px: konsola bez błędów, bez poziomego przewijania; „Aktywuj” nie klikane.
  - Decyzja usera 31.12: w Kauflandzie nic nie aktywuje się automatycznie (automat w Lidlu bez zmian). API daje adres zdjęcia kuponu (`productImage`), nieużywany.
  - Do K4: powiadomienie o obserwowanym kuponie Kauflanda otwiera stronę Lidla (wzorzec głębokiego linku w `base.html` nie ma `/kaufland`).
  - Sprzed K3u, poza zakresem: „Kupony pojawią się po pierwszym sprawdzeniu” także po udanym sprawdzeniu bez darmowych kuponów; `#kupony-<konto>` nie otwiera zakładki przy pełnym wczytaniu strony z 2+ kontami.
- [x] K4 oferty, alerty i reszta — **Zakupy 1.18.0 wydane i zainstalowane** 2026-12-31 (backup), `PLAN_E34_4.md`; 1081 testów, ruff, mypy zielone, pubguard 0 oflagowanych. **Roadmapa E34 zamknięta.**
  - Na żywo: oferta Kauflanda dała 1 promocję na produkt z paragonów (log); wyszukiwarka 390 px pokazuje kupony Kauflanda, konsola bez błędów. Automatu aktywacji kuponów Kauflanda nie ma (decyzja usera).
  - Pominięte (brak działającego źródła): nagrody, dostępność, ceny półkowe poza ofertą tygodnia.
  - Otwarte: push o promocji Kauflanda otwiera zakładkę z samymi kuponami; kod sklepu inny niż `PL<4 cyfry>` wyłącza ofertę bez wpisu w logu; brak gwiazdki przy promocji Kauflanda w wyszukiwarce; brak testu `DailyJob` dla `path="/kaufland"`.

Rozpoznane już otwarte klienty: https://github.com/shinzo13/kaufland-cli i https://github.com/BlackDark/kaufland-api.
