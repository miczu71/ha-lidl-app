# Roadmapa — Lidl Plus

**Cel: oszczędność.** Nie przegapić kuponów i promocji na produkty, które i tak kupujemy. Sukces = zł
zaoszczędzone miesięcznie (kupony + promocje na produktach z historii), widoczne w add-onie.

## Ustalenia

1. Kilka kont Lidl Plus (po jednym na osobę); każde ma własne kupony, lista zakupów jest wspólna.
2. Automatycznie: pobieranie paragonów, kuponów i gazetek, **aktywacja kuponów pasujących do historii**,
   powiadomienie o nowych dopasowaniach. Ręcznie: aktywacja pozostałych kuponów.
3. Lista zakupów trafia na wspólną listę `todo.*` w HA (z adnotacją o promocji/kuponie).
4. Dopasowanie nazw: kod artykułu → reguły/fuzzy → AI dla niepewnych → potwierdzenia użytkownika zapamiętywane.
5. Logowanie ręczne w przeglądarce PC; hasła nigdy nie trafiają do add-onu.

## Wyniki rozpoznania (E0)

- Logowanie OAuth PKCE (`LidlPlusNativeClient`) działa bez dodatkowego add-onu z przeglądarką.
- **Paragony:** API zwraca historię od kilku lat w paczkach rocznych (`yearOffset` 0–5, dalej HTTP 400);
  pozycje są tylko w HTML paragonu (nazwa, kod artykułu, ilość, cena). Parser z upstream wymaga deduplikacji
  pozycji i pomijania linii daty/rabatów.
- **Kupony:** kilkadziesiąt aktywnych, większość z `articleIds` — **te same kody co na paragonach**, więc
  dopasowanie kuponów do historii działa po kodzie, bez AI. Część kuponów jest ogólna (rabat od kwoty zakupów).
- **Gazetki:** publiczne API `endpoints.leaflets.schwarz/v4/overview?client_locale=lidl/pl-PL` (bez logowania).
  Brak ustrukturyzowanych produktów; PDF ma warstwę tekstową (nazwy, ceny, „Aktywuj kupon”). Plan: tekst ze
  współrzędnymi (`pdftotext -bbox-layout`) → grupowanie w kafelki → model językowy.
- Aplikacja Lidl Plus na telefonie po zalogowaniu z add-onu pozostaje zalogowana.

## Decyzje techniczne

- **Stirling-PDF nie wnosi nic ponad `pdftotext`** (sprawdzone na gazetce: ten sam rozsypany układ kafelków,
  OCR niepotrzebny, a instancja ma tylko język angielski). Do gazetek: `pdftotext -bbox-layout` → kafelki → model.
- Kupony dopasowujemy po kodzie artykułu (bez AI); AI służy głównie gazetkom i skróconym nazwom z paragonów.
- `yearOffset=5` wystarcza: pierwsze konto ma paragony od 2019-05-10, 327 unikalnych (lista z paczek rocznych ma
  7 duplikatów na styku lat, dedup po id). Wyczerpanie historii poznajemy po HTTP 400 przy offsecie > 0.

## Stan i otwarte sprawy (2026-10-07)

- [x] E0 rozpoznanie, E1 add-on 0.1.0 (release `v0.1.0`), CI (testy, ruff, mypy, budowa arm64/amd64), D1 nowy styl (0.2.0).
- [x] E2 zakończone (2026-10-07, wydania 0.3.0 i 0.3.1, import na żywo zweryfikowany): 327 paragonów, 327 szczegółów, 0 pominiętych, 0 nierozpoznanych; wydatki w czasie od 2019 (suma 58 942 zł po rabatach, bez kaucji — zgodna z sumą paragonów ~58 958 zł z kaucjami); oszczędności z rabatów na pozycjach: 6 183,79 zł (kupony Lidl Plus 4 056,06 zł, promocje 2 127,73 zł).
- [x] Konto pierwszej osoby połączone w panelu (add-on 0.2.0 na żywo).
- [x] Konto drugiej osoby połączone i zaimportowane (2026-10-07: 197 paragonów, 0 nierozpoznanych).
- [x] **0.3.1 (wydane):** luka — przycisk „Pobierz historię” jest tylko w stanie pustym, a dzienny import i „Wznów teraz” pomijają konta bez paragonów, więc drugiego konta nie da się zaimportować z panelu. Poprawka: w stanie „ok” wiersz każdego połączonego konta bez historii z przyciskiem + test.
- [x] „Show in sidebar” włączone (potwierdzone 2026-10-07).
- [x] Test rotacji tokenu (2026-10-08): oba konta działają ponad dobę po logowaniu i po kilkunastu restartach
  (każdy wczytuje refresh token z pliku); przebieg 07:00 i „Sprawdź połączenie” 16:57 bez błędu — nowy refresh token jest zapisywany.
- [x] Poranne 07:00 i przypomnienie o zdrapkach 18:00 — sprawdzone 2026-10-20 w Statusie: poranne przebiegi codziennie OK,
  przypomnienie o zdrapkach wysłane 2026-10-17 18:00.
- [ ] Opcjonalnie `impeccable init` (`PRODUCT.md`) — UI na razie wzorowany na Budżecie.

## Etapy

Każdy etap niesie wartość sam z siebie; po każdym checkpoint.

- **E1 Szkielet add-onu i logowanie kont** — ✅ 0.1.0 (wydane, zainstalowane, UI sprawdzone w HA; CI zielony).
- **D1 Nowy styl wizualny w Claude Design — tor niezależny od E2–E6, kolejność do ustalenia** (UI rośnie od E3,
  więc najlepiej przed kuponami). Dziś panel ma styl Budżetu; nowy styl ma **naśladować wygląd strony i aplikacji
  Lidl**. Powstaje w Claude Design (Artifact typu *Design*: kanwa z makietami; systemu designu na koncie jeszcze
  nie ma, więc zakładamy własny), a do repo trafia tylko wynik. Kroki (każdy z checkpointem):
  1. *Referencje:* zrzuty publicznej strony lidl.pl (Playwright, desktop i mobile) oraz ekranów aplikacji
     (dostarcza użytkownik z telefonu). Zostają lokalnie, **poza repo** (prawa autorskie). Wgranie ich do
     artefaktu Claude Design to wysłanie do zewnętrznej usługi (artefakt jest domyślnie prywatny, bez
     udostępniania) — zgoda użytkownika przed wgraniem.
  2. *System designu* (Artifact typu *Design System*, „Lidl Plus styl”; **v1 gotowy 2026-10-07**, prywatny:
     https://claude.ai/artifact/7Dc5dqGHZaj5dCmRHyxu1u; 7 komponentów, okładka; bez zrzutów, tylko tokeny i opis): paleta, typografia, kształty,
     komponenty (przyciski, chipy, kafelki kuponów, listy), ruch; kontrast ≥ 4,5:1 (żółć na bieli zwykle nie
     przechodzi — osobne warianty tekstowe); wolne od licencji fonty i ikony SVG o podobnym charakterze.
  3. *Makiety* (Artifact typu *Design*; **v1 2026-10-07: konta i logowanie, telefon i komputer**, prywatny:
     https://claude.ai/artifact/QZrsn5Vf3MXYcoDxQnGCvS; kolejne ekrany dochodzą z etapami E2–E5): ekrany konta, logowania, a później kupony, ranking produktów, gazetki,
     lista zakupów — desktop i telefon; iteracje z użytkownikiem w przeglądarce.
  4. *Akceptacja:* zestawienie obok siebie (referencja ↔ makieta), decyzja użytkownika.
  5. *Wdrożenie w add-onie* (✅ 0.2.0, 2026-10-07; `docs/DESIGN.md`, Figtree lokalnie): tokeny i zasady z zaakceptowanego systemu do repo (`docs/DESIGN.md` + `app.css`),
     podmiana szablonów, weryfikacja w przeglądarce (desktop i telefon), cache-busting, wydanie skillem
     `release`. Do implementacji skill `impeccable` (`init` → `PRODUCT.md`, potem `document`).
  Ograniczenia: naśladujemy **styl** (paleta, kształt, charakter), bez logo, znaków towarowych i zastrzeżonych
  fontów Lidl; zastrzeżenie „nieoficjalny, niepowiązany z Lidl” zostaje widoczne w UI i README.
  Decyzje (2026-10-07): wzorzec = **aplikacja** (strona i aplikacja są do siebie podobne; przy różnicach wygrywa
  aplikacja); motyw **jasny**; D1 robimy **przed E2**; zrzuty z aplikacji dostarcza użytkownik wklejając je do
  czatu; zgoda na wgranie referencji do prywatnego artefaktu Claude Design (po osobnym „go” przy kroku 2).
- **E2 Historia paragonów:** import całej historii wszystkich kont (powoli, z przerwami), deduplikacja pozycji,
  normalizacja produktów, ranking „najczęściej kupowane” (częstość, cena, ostatni zakup). Na początek **punkt
  odniesienia oszczędności**: lista paragonów ma pola `savings` i `couponsUsedCount` — suma „ile oszczędzaliśmy
  zanim add-on cokolwiek zmienił”, do porównania w KPI. Plan i decyzje (2026-10-07): `docs/PLAN_E2_historia.md`
  — ranking i KPI dla całego domu, pierwszy import ręcznie potem codziennie, grupowanie po kodzie artykułu.
  Podetapy: E2.1 dane (parser, SQLite, sync), E2.2 UI „Produkty”, E2.3 wydanie 0.3.0 i import na żywo.
- **Wnioski z E2 (ważne dla E3–E8):** (1) Paragony mają dwa formaty: HTML (od 2026-03-27) i NATIVE (`itemsLine`, 2019–03.2026);
  kody produktów się nie pokrywają (NATIVE: EAN/PLU, HTML: numer artykułu = kody kuponów), więc produkty łączymy
  po jednoznacznej nazwie (28 połączonych na próbce), reszta zostaje pod kluczem `n:<EAN>`. (2) Pole `savings` z listy
  paragonów jest wypełnione tylko dla 6 najnowszych paragonów i zaniża oszczędności ~30×; liczymy z rabatów pozycji
  (opis „Lidl Plus kupon/voucher” = kupon, reszta = promocja). (3) Wersja 0.3.0 cicho pomijała starsze paragony —
  dlatego 0.3.1 liczy i pokazuje paragony nierozpoznane. (4) Dla E7: ceny jednostkowe z obu formatów są w bazie
  (`items.unit_price`, ważone w kg); dla produktów tylko ze starego formatu jest tylko klucz `n:<EAN>`.
- **Kaucje i dane z paragonów (0.3.2–0.3.3, 2026-10-07):** kaucje czytamy z podsumowania paragonu HTML — „wydania” to kaucje
  pobrane, „przyjęcia” to zwroty (zwrot kaucji plus „Opak bez kau”); pozycje po rabatach + pobrane − zwrócone = kwota paragonu
  (zweryfikowane na 14 prawdziwych paragonach i na żywo: dom 100 952,74 zł zapłacone, kaucje pobrane 76,00 zł, zwrócone 42,70 zł).
  W NATIVE kaucje są tylko pobierane. Przy okazji ponownego pobrania zapisujemy: godzinę zakupu (czas lokalny, nie przeliczać
  strefy — końcówka `+00:00` z listy jest mylna), sklep (kod, nazwa, adres, kod pocztowy, miejscowość), sposób płatności, użyte
  kupony (`ticket_coupons`), opis rabatu i flagę ważenia przy pozycji oraz oczyszczoną, skompresowaną kopię szczegółu paragonu
  (`ticket_raw`, ~1,3 MB na ~520 paragonów, bez karty/kasjera/danych fiskalnych). Zmiany parsera przetwarzamy teraz lokalnie z kopii
  (`PARSER_VERSION`), bez pytania Lidla. Dane czekają na ekrany: heatmapa dzień × godzina i ranking sklepów (dane już są;
  mapa wymaga współrzędnych sklepów — geokodowanie w zewnętrznej usłudze albo ręcznie, decyzja otwarta), analiza kuponów (E3),
  ceny w czasie (E7), przeglądarka paragonów (E8).
- **Kolejność (2026-10-07): E11 → E3.**
- **E11 Lista „produkty kuponowe” — reguły dla E3** (zatwierdzone 2026-10-07; plan: `docs/PLAN_E11_kupony.md`):
  produkty kupione ≥3 razy w ostatnich 12 miesiącach, lista wspólna dla domu, przełącznik „auto-aktywuj”
  domyślnie włączony (zapisujemy tylko odznaczenia); produkty z samym kluczem `n:<EAN>` bez kodu kuponu.
  E3 czyta zbiór kodów z `auto_activate_codes()`. Podetapy: E11.0 docs ✅, E11.1 dane ✅, E11.2 ekran „Kupony”
  (`/kupony`) ✅, E11.3 wydanie 0.4.0 ✅ (2026-10-07, na żywo: 206 kandydatów, 187 z auto-aktywacją, 19 bez kodu
  kuponu; odznaczenie przetrwa przeładowanie). Próg 3 zostaje (decyzja 2026-10-07), bez filtra.
- **E13 Wyszukiwanie i zmiany na żywo, spójny okres rankingu** (zgłoszone 2026-10-07; plan:
  `docs/PLAN_E13_na_zywo.md`): ranking liczony z zakresu dat wykresu (naprawa pustego „Wykres” dla produktów
  niekupowanych od roku), wyszukiwanie na żywo (htmx jak w Budżecie) na Produktach i Kuponach, kontrolki,
  przełączniki i aktywacja bez przeładowania. Wydanie razem z E3 (0.5.0). Podetapy: E13.0 docs ✅, E13.1 ranking ✅,
  E13.2 Produkty ✅, E13.3 Kupony ✅ (2026-10-07; wydanie w 0.5.0).
- **E14 Którą kartę wziąć** (zgłoszone 2026-10-07 po pierwszej aktywacji; plan: `docs/PLAN_E14_karta.md`): kupony
  różnią się między kontami, a na zakupach skanuje się jedną kartę — poranne powiadomienie poleca kartę (aktywne
  kupony na nasze produkty × częstotliwość zakupów), czytelniejszy format, z grupy kuponów SSC najniższy rabat,
  poprawka wyszukiwania (top 200). Wydanie 0.6.0. Podetapy: E14.0 docs ✅, E14.1 wyszukiwanie ✅, E14.2 logika ✅,
  E14.3 powiadomienie ✅, E14.4 wydanie ✅ (0.6.0, 2026-10-07; powiadomienie z rekomendacją karty dotarło na oba telefony, dotknięcie otwiera panel — potwierdzone). **E14.5** (prośba 2026-10-07): listy kuponów kont jako
  zakładki w jednym rzędzie, na starcie zwinięte; znacznik „wspólny” / „tylko <osoba>” przy kuponie ✅ (0.6.1 na żywo).
- **E15 Obserwowane produkty** (zlecone 2026-10-07): z listy kupowanych produktów wybieram produkt (wyszukiwanie
  na żywo jak na Produktach) i włączam śledzenie; gdy produkt pojawi się w kuponach albo promocjach, przychodzi
  powiadomienie. Kupony: dopasowanie po kodzie artykułu (`articleIds`), dla produktów z samym `n:<EAN>` po nazwie.
  Promocje: wymagają danych z gazetek (E4), tam tylko po nazwie. **Wywiad 2026-10-08** (plan:
  `docs/PLAN_E15_obserwowane.md`): E3/E4 już powiadamiają o całej liście E11, więc E15 = **wyróżnienie** kilku
  ważnych produktów — gwiazdka na liście „Kupowane regularnie” (tylko kod artykułu, gwiazdka włącza auto-aktywację),
  lista wspólna, osobny push `notify.family` (tag `lidl-obserwowane`) tylko o nowych kuponach i promocjach od dziś,
  poranne bez zmian. Podetapy: E15.0 docs ✅, E15.1 dane i powiadomienie ✅, E15.2 panel ✅ (gwiazdka, obserwowane na górze listy), E15.3 wydanie ✅ (0.11.0 na żywo 2026-10-08; test: gwiazdka na 2 produktach + 2× „Sprawdź teraz” → jeden push `lidl-obserwowane`, bez powtórki — potwierdzone na telefonach). **E15 ZAKOŃCZONE.** E15.4 (2026-10-08): gwiazdka także dla produktów spoza listy przez Szukaj w Kuponach („Inne kupowane produkty”), wydanie 0.12.0 ✅ (na żywo 2026-10-08 16:52; gwiazdka na „Filet z indyka XXL” działa).
- **Propozycje z przeglądu rynku** (zlecone 2026-10-07; każdy wymaga wywiadu przed startem, kolejność z użytkownikiem):
  - **E16 Skuteczność auto-aktywacji i licznik efektu** (wywiad 2026-10-08, plan: `docs/PLAN_E16_skutecznosc.md`;
    E16.1 archiwum kuponów zamiast kasowania ✅ 0.9.2 → E16.2 sekcja „Efekt kuponów” w Kuponach ✅ 0.10.0, 2026-10-08;
    0.12.1: porównanie z okresem sprzed add-onu ukryte do 6.11 (wcześniej okno 30 dni zawiera dni sprzed add-onu, „−40%” było artefaktem);
    wyniki kuponów aktywowanych przed 0.9.2 i kupony ogólne mają status „Brak danych” — dopasowanie ogólnych po
    `ticket_coupons` do rozpoznania na prawdziwych paragonach): ile aktywowanych kuponów faktycznie wykorzystaliśmy
    (`coupons` ↔ `ticket_coupons`), a ile przepadło; miesięczne oszczędności przed add-onem i po nim (punkt
    odniesienia z E2). Realizuje miarę sukcesu z nagłówka roadmapy. Dane już są.
  - **E17 Przypomnienie przy sklepie:** gdy telefon wejdzie w strefę HA wokół sklepu Lidl — którą kartę wziąć
    i ile kuponów aktywnych (dziś stałe 07:00 z E14). Wymaga stref sklepów, czyli współrzędnych (decyzja z E10:
    geokodowanie albo ręcznie); do ustalenia: strefy w HA czy w add-onie, kto/które telefony, jak nie dublować.
  - **E18 Shrinkflation:** mniejsza gramatura przy tej samej cenie — gramatura z nazwy produktu, porównanie ceny
    za kg/l w czasie. Rozszerzenie E7; do ustalenia: odczyt gramatury (reguły czy AI), produkty ze zmienionym kodem.
  - **E19 Miesięczne podsumowanie** (w stylu rocznego „Lidl Wrapped”): powiadomienie raz w miesiącu — wydatki,
    oszczędności, top produkty, zmiana vs poprzedni miesiąc. **Wywiad 2026-10-09** (plan: `docs/PLAN_E19_podsumowanie.md`):
    ciekawostka, nie narzędzie decyzji; push 1. dnia o 10:00 do obojga (tag `lidl-podsumowanie`) + nowa zakładka
    „Miesiące” z archiwum; treść: liczby miesiąca, produkty, rekordy i rytm, historia. Podetapy: E19.0 docs ✅,
    E19.1 dane ✅, E19.2 strona ✅ (bez osobnej makiety — user: bez checkpointów; zweryfikowana w przeglądarce
    na danych demo), E19.3 push ✅, E19.4 wydanie 0.16.0. Ustalenie: HA ignoruje podstronę w `/app/<slug>/…`
    (sprawdzone na żywo), więc dotknięcie powiadomienia otwiera Konta — tam przez 7 dni link do podsumowania;
    bieżący miesiąc bez porównań i miejsca do jego końca. ✅ Push 2026-11-01 10:00 wysłany (Status: „Podsumowanie 2026-10: wysłane”, sprawdzone 2026-11-03).
  - **E20 Zdrapki, progi nagród, Pieczątka Plus:** postęp do progu („brakuje 23 zł do nagrody”), przypomnienie
    o niezdrapanych zdrapkach i ich ważności. **Najpierw rozpoznanie:** czy API (biblioteka upstream lub ruch
    aplikacji) udostępnia te dane; bez tego etap odpada. Wstępne rozpoznanie (2026-10-07): klienci open source tego
    nie mają, ale istnieją hosty `purchaselottery`, `couponplus`, `stampcard` `.lidlplus.com`. E20.0 ✅ (2026-10-08,
    analiza statyczna APK 17.11.6): **wykonalne** — GET-y tylko do odczytu na zdrapki (`v2/{country}/lotteries`:
    typ, status, `expirationDate`), progi Coupon Plus (`reachedAmount`, `goals[].value`) i pieczątki (`unitsAchieved`,
    `unitsPerPrize`). E20.1 ✅ (próbny GET): zdrapki i Coupon Plus działają, pieczątek brak (404). Projekt zatwierdzony
    2026-10-08: zdrapki w porannym + przypomnienie 18:00 w ostatnim dniu, Coupon Plus graficznie w panelu;
    podetapy E20.2–E20.6 (wydanie 0.7.0) w `docs/PLAN_E20_nagrody.md`. E20 ✅ (0.7.0 i 0.7.1 na żywo 2026-10-08;
    przypomnienie 18:00 czeka na pierwszą zdrapkę).
- **E21 Łączenie starych i nowych nazw** (z pomysłu; wywiad przed startem): łączenie produktów, którym zmieniła się
  nazwa i kod (np. „Banany Premium luz” → „Banany luz”) — dziś most działa tylko przy identycznej nazwie. Diagnoza E7.5
  (2026-10-08): 316 produktów ze starych paragonów (20 pp. wydatków z 12 mies.) nie łączy się z nowymi kodami, bo stare
  paragony skracają nazwy inaczej („Winog.jas.bezp.500g” ↔ „Winogrono j.bezp.500”). Dotyczy też rankingu Produktów,
  listy kuponowej E11 (zaniżone liczby zakupów) i porównania cen E7. **Wywiad 2026-10-08** (plan:
  `docs/PLAN_E21_laczenie.md`): pary stary `n:` ↔ nowy kod dopasowuje jednorazowo Claude z eksportu, pewne łączą się
  same, wątpliwe do potwierdzenia w Produktach. Podetapy: E21.0 docs ✅, E21.1 eksport (0.14.0, 0.14.1 wszystkie nowe kody) ✅, E21.2 dopasowanie ✅, E21.3 połączenia (uproszczone: import samych pewnych par, bez karty) ✅ 0.14.2.
  **ZAKOŃCZONE 2026-10-08:** 87 połączeń, pokrycie Cen 45% → 47% — luka to głównie zmiana koszyka, nie nazwy. Przegląd wątpliwych par: 18 z 39 przyjętych → 107 połączeń, pokrycie 48%.
- **E22 Wydajność, domyślne Kupony, gazetka bez stron nie-spożywczych** (zlecone 2026-10-09; plan:
  `docs/PLAN_E22_wydajnosc.md`): Kupony jako widok domyślny, bez „Sprawdź teraz”; zakładki < 300 ms (na żywo
  Ceny ~2 s, Kupony ~1,1 s); gazetka pomija strony informacyjne, porównania cen, odzież, narzędzia, rośliny i znicze
  (żywność + drogeria zostają). Podetapy: E22.0 docs, E22.1 Kupony domyślne, E22.2 cache i Ceny w jednym przejściu,
  E22.3 lżejsze Kupony, E22.4 filtr stron gazetki, E22.5 wydanie 0.18.0 i pomiar. **E22 ZAKOŃCZONE 2026-10-09
  (0.18.0 na żywo):** Ceny 2,0 s → 31 ms, Kupony 1,1 s → 240 ms, Produkty/Miesiące ~200 ms; gazetka 8.10 = 15 paczek zamiast 20.
- **E23 Zakładka „Status”** (wywiad 2026-10-12; plan: `docs/PLAN_E23_status.md`): zastępuje czytanie logu —
  przebiegi zaplanowane krok po kroku, import paragonów, gazetki i zapytania AI, sesje kont i system; dziennik
  zdarzeń 30 dni; kropka na chipie i push do Osoby 1 przy problemie. Podetapy: E23.0 docs, E23.1 dziennik
  zdarzeń, E23.2 strona (makieta przed kodem), E23.3 alerty, E23.4 wydanie 0.20.0.
  **E23 ZAKOŃCZONE 2026-10-13 (0.20.0 na żywo):** wariant C makiety (werdykt + zakładki + oś czasu), dziennik
  `events` 30 dni, alerty co 15 min (opcja `alert_notify`, pusta = tylko kropka); na żywo „Wszystko działa”.
- **E24 Sync paragonów co godzinę + naprawa gazetek** (wywiad 2026-10-14; plan: `docs/PLAN_E24_sync_gazetki.md`):
  sync tylko paragonów co godzinę 7–23 w dni handlowe (pn–sob + niedziele handlowe z ustawy), bez kuponów
  i powiadomień; gazetki: modele spoza Google przez `auto:vision` (po pomiarze), mniejsze paczki (po pomiarze),
  porzucone paczki wracają następnego dnia. Diagnoza: 1 sukces na 73 próby modeli Google (500/503/429).
  Podetapy: E24.0 docs ✅, E24.1 pomiar modeli ✅ (wynik w `docs/PLAN_E24_sync_gazetki.md`: modele spoza Google
  zmyślają dopasowania → decyzja usera: Google z ponawianiem, Mistral awaryjnie + filtr nazw), E24.2 gazetki ✅,
  E24.3 paragony co godzinę ✅, E24.4 wydanie 0.21.0.
  **E24 ZAKOŃCZONE 2026-10-14 (0.21.0 na żywo 19:02, release v0.21.0):** 373 testy, simplify + code-review (7 z 9 uwag
  poprawionych). Na żywo: paczka 13 gazetki, porzucona wcześniej po 30 próbach, przetworzona zaraz po starcie; Status
  „Wszystko działa”, Gazetka „Gotowa: 13 trafień”. Do sprawdzenia: pierwszy godzinny import o pełnej godzinie (puste
  przebiegi nie zostawiają wpisu — dowodem będzie wpis „Import …” przy nowym paragonie), fallback Mistrala w logu
  zapytań AI przy kolejnej awarii Google. Otwarte: lokalny model wizyjny (RTX 2070 Super 8 GB) — niemierzony.
  **Sprawdzone 2026-10-20 w Statusie:** godzinny import działa (nowe paragony 14.10 20:00, 16.10 17:00, 17.10 10:00);
  gazetka 19–21.10 przy błędach 502/429 Google przeszła cała na `ministral-14b-2512` (19/19 paczek, 30 trafień).
  Rollback: wydanie 0.21.1 z `git revert`, user przywraca listę `llm_vision_models`; bez zmiany schematu bazy.
- **E3 Kupony — automatyczna aktywacja** (wywiad 2026-10-07; plan: `docs/PLAN_E3_kupony.md`): sekcje AllStores
  i SSC; kupon produktowy, gdy trafia kod z `auto_activate_codes()`, ogólne zawsze; raz dziennie o `run_time`
  (07:00) + „Sprawdź teraz”; jedno powiadomienie `notify.family` z datami ważności; panel z bieżącymi kuponami
  i ręczną aktywacją; start w trybie próbnym (`auto_activate` wyłączone). Podetapy: E3.0 docs ✅, E3.1 test
  aktywacji ✅, E3.2 dane i logika ✅, E3.3 harmonogram i powiadomienie ✅, E3.4 panel ✅, E3.5 wydanie 0.5.0 ✅ (2026-10-07: 0.5.0 na żywo, `auto_activate`
  włączone, pierwsza aktywacja 17:09 — kupony aktywne w aplikacji, potwierdzone). **E3 i E14 ZAKOŃCZONE 2026-10-08:**
  pierwszy samodzielny przebieg 07:00 zaimportował oba konta i aktywował nowe kupony; ujawnił codzienne 409 — Lidl
  pozwala na jeden aktywny rabat od kwoty zakupów, także między sekcjami („min. 200 zł” leży w AllStores bez kodów
  artykułów). Poprawka: kupony ogólne to jedna grupa, aktywujemy najniższy, gdy żaden nie jest aktywny (0.7.1 SSC,
  0.7.2 wszystkie sekcje; „Sprawdź teraz” na 0.7.2 bez 409).
- **E4 Gazetki — promocje na nasze produkty** (wywiad 2026-10-08; plan: `docs/PLAN_E4_gazetki.md`): linia
  „Promocje od dziś” w porannym powiadomieniu 07:00, produkty = lista E11. E4.0 rozpoznanie ✅ (2026-10-08): kody
  i daty bez logowania z lidl.pl (`q/api/search`, Żywność i napoje) i `offers.lidlplus.com/app/api/v4/PL/{sklep}/offers`;
  gazetka (JSON/PDF) bez kodów żywności → AI (freellmapi, przypięty model). Podetapy: E4.1 źródła z kodami ✅ (0.8.0 na żywo
  2026-10-08; lista promocji w pamięci, bez tabeli; na lidl.pl większość „promocji” to ceny kuponowe Lidl Plus → pomijane,
  bo aktywuje je E3; dziś 4 zwykłe obniżki na lidl.pl + 16 ofert sklepu, 1 trafienie w nasze produkty),
  E4.2 próba AI ✅ (2026-10-08: tekst PDF niewystarczający, obrazy Gemini najlepsze; limity darmowe 20 zapytań/dzień
  na model Gemini Flash), E4.3 AI w add-onie ✅ wydane (0.9.0 + 0.9.1, 2026-10-08: obrazy stron w paczkach po 5,
  kolejka modeli, postęp w bazie) — ✅ zweryfikowane 2026-11-03: gazetki 22.10, 26.10, 29.10 i 2.11 przetworzone w całości (17–19 paczek, pojedyncze HTTP 502 ponawiane), poranne przebiegi z liczbą promocji i powiadomieniem. **0.12.2 (2026-10-08, diagnoza):** (1) lidl.pl odpowiadał 401 na KAŻDE
  zapytanie add-onu przez `Accept: application/json` (CDN cache'uje 200 na 5 min bez względu na Accept, stąd pozorna
  losowość) — lidl.pl pytamy bez `Accept`; (2) poranna linia brała tylko promocje ze startem dziś, więc gazetka
  przetworzona po 07:00 dnia startu przepadała — teraz „Nowe promocje” = trwające i jeszcze niezgłoszone (klucze `m:`
  w `watched_sent`). Na żywo: start bez 401, „Promocje: 67 pozycji”.
- **E5 Proponowana lista zakupów:** produkty „pora kupić” (cykl zakupów) + promocje/kupony → `todo.*`; licznik oszczędności.
- **E6 Integracja z Budżetem Domowym:** dopasowanie paragonu do transakcji kartą (data + kwota), podział na kategorie. **0.19.0 na żywo (2026-10-12, wspólnie z M29 Budżetu):** kategorie produktów `food`/`drugstore`/`kids`/`nonfood`
  i eksport `/share/lidl/receipts.json`; historia sklasyfikowana (E6.2), 24 produkty do przeglądu; plan i wynik
  `docs/PLAN_E6_budzet.md`. Dopasowanie do płatności — Budżet M29 E4–E6. **E6 ZAKOŃCZONE 2026-10-12** (Budżet 0.50.0 +
  Lidl 0.19.1: 183 paragony dopasowane automatycznie, 3 do wyboru u użytkownika, auto-podział transakcji na kategorie).
- **E7 Śledzenie cen produktów w czasie** (zlecone 2026-10-07): z bazy historii (E2) bierzemy ceny jednostkowe
  produktów (`items.unit_price` per kod artykułu) i porównujemy je w czasie. Panel z prezentacją wyników:
  zmiana ceny produktu (pierwsza ↔ ostatnia, wykres ceny w czasie), sortowanie listy po zmianie ceny, **top 5
  inflacji** (największe podwyżki) i inne analizy do ustalenia. Do rozstrzygnięcia w wywiadzie przed startem:
  cena półkowa czy po rabatach (paragon ma obie), produkty ważone (cena za kg), kody, które zmieniły się w
  czasie (grupujemy po kodzie — zob. E2), minimalna liczba zakupów i okres do porównania, inflacja koszyka
  jako całości. **Wywiad 2026-10-08** (plan: `docs/PLAN_E7_ceny.md`): cena półkowa główna + zapłacona na wykresie,
  zmiana r/r (mediana 3 mies. vs te same 3 mies. rok wcześniej), koszyk ważony wydatkami 12 mies., nowa zakładka
  „Ceny”, bez powiadomień. Podetapy: E7.0 rozpoznanie ✅, E7.1 obliczenia ✅, E7.2 zakładka ✅ (makieta zaakceptowana; wykresy z całej historii), E7.3 wydanie 0.13.0 ✅ (pokrycie r/r 30%), E7.4 diagnoza pokrycia ✅ (0.13.1: porównane 30%, niekupowane od 3 mies. 46%, nowe 14%), E7.5 udział starych kodów `n:` ✅ (0.13.2: 20 pp. wydatków to niepołączone stare kody, ~26 pp. rzadkie zakupy), E7.6 okna 6 mies. (0.13.3); łączenie nazw → E21; E7.7 próg top 5 ≥ 50 zł/rok ✅ (0.14.3). **E7 ZAKOŃCZONE 2026-10-08** (Kiwi: prawdziwe ceny, nie błąd).
- **E8 Moduł paragonów — przeglądarka historii** (zlecone 2026-10-07; w E2 świadomie pominięta, teraz dochodzi jako
  osobny moduł/zakładka obok Produktów i Kont): lista wszystkich paragonów wraz ze szczegółami do przeglądania.
  Dane już są w bazie (`tickets` + `items`: data, sklep, konto, kwota, pozycje z ilością i ceną, rabaty z podziałem
  na kupony i promocje, kaucja), więc to głównie widok. Zakres wg zlecenia: przegląd listy paragonów, widok
  szczegółów paragonu (pozycje, rabaty, suma), **wyszukiwanie produktu: kiedy był kupowany i na jakich paragonach**
  (z cenami), „itp.” — do dopracowania w wywiadzie przed startem: filtry (zakres dat, sklep, konto, kwota),
  sortowanie i paginacja (setki paragonów), przejścia z rankingu Produktów i wykresu do paragonów danego produktu
  (i odwrotnie), pokazanie paragonów nierozpoznanych (dziś tylko licznik), czy pokazywać oryginalny wygląd
  paragonu czy własny układ. Niezależny od E3–E7, korzysta z danych E2; kolejność do ustalenia.
  **Wywiad 2026-10-08 (plan: `docs/PLAN_E8_paragony.md`):** cel = znaleźć zakup produktu (kiedy, gdzie, za ile);
  nowa zakładka „Paragony”: Szukaj w całej historii → produkty → zakupy produktu → paragon (własny układ,
  podświetlony produkt); lista paragonów po miesiącach z filtrami konto/sklep/daty, nierozpoznane oznaczone;
  tylko odczyt. Podetapy: E8.0 docs ✅, E8.1 dane ✅, E8.2 zakładka ✅, E8.3 zakupy produktu + linki ✅, E8.4 wydanie
  0.15.0 ✅ (na żywo 2026-10-08 ~23:36: 524 paragony na liście = KPI Produktów, wszystkie 524 rozliczają się do grosza
  — pozycje − rabaty + kaucje = zapłacono; Szukaj znajduje stare nazwy). **E8 ZAKOŃCZONE.** Do decyzji: produkty
  o tej samej nazwie pod różnymi kodami (np. dwa „Winogrono Red Globe”) pokazują się osobno — kandydaci do łączenia (E21).
- **Propozycje na bazie danych z 0.3.3** (2026-10-07; to pomysły, nie zatwierdzone etapy — każdy wymaga wywiadu przed startem,
  kolejność z użytkownikiem; dane potrzebne do E9–E11 są już w bazie):
  - **E9 Rytm zakupów (heatmapa):** heatmapa dzień tygodnia × godzina (liczba zakupów i/lub wydatki), trendy w czasie. Dane:
    `tickets.purchased_at` (czas lokalny; nie przeliczać strefy). Bez zewnętrznych usług.
  - **E10 Sklepy:** ranking sklepów (wizyty, wydatki, średni paragon, ostatnia wizyta), podział per konto; na próbce pierwszego
    konta 13 sklepów, jeden z ~216 wizytami z 327. **Mapa sklepów** wymaga współrzędnych, których paragon nie ma: geokodowanie adresów
    w zewnętrznej usłudze (publiczne adresy sklepów, ale wysyłka na zewnątrz — zgoda użytkownika) albo ręczne wpisanie kilkunastu
    sklepów; decyzja otwarta. Dane: `tickets.store_*`.
  - **E9 + E10 razem: zakładka „Rytm”** (wywiad 2026-10-09; plan: `docs/PLAN_E9_rytm.md`): ciekawostka bez powiadomień;
    heatmapa dzień × godzina (wizyty, przełącznik na wydatki), tabela sklepów z linkiem do Paragonów i mapa sklepów.
    Współrzędne z publicznej listy sklepów Lidl Plus (`stores.lidlplus.com/api/v2/PL`, anonimowo; Nominatim
    niepotrzebny); tabela `store_geo`. Podetapy: E9.0 docs ✅, E9.1 dane ✅, E9.2 rozpoznanie współrzędnych ✅, E9.3 współrzędne
    w add-onie ✅, E9.4 strona ✅ (makieta zaakceptowana), E9.5 wydanie 0.17.0 ✅. **E9 i E10 ZAKOŃCZONE 2026-10-09:**
    na żywo 15 z 15 sklepów ze współrzędnymi, 524 z 524 paragonów z godziną, wizyty sklepu = liczba paragonów
    w Paragonach z jego filtrem (262 = 262). Jeden paragon ma godzinę 01:46 (dane Lidla), więc heatmapa „Cała
    historia” zaczyna się od 1:00. Do decyzji: nazwa sklepu powtarza adres („Miasto A, ul. X” + „X, kod Miasto A”).
  - **E27 Zakładka „Oszczędności” (analiza kuponów i promocji)** (wywiad 2026-11-04; plan: `docs/PLAN_E27_oszczednosci.md`;
    zastępuje pierwotny opis E11): ciekawostka bez powiadomień; filtry jak w Rytmie (konto, 12 mies./cała historia), KPI, trend
    miesięczny kupony + promocje (stos), ranking kuponów po produkcie z kolumną „użyty N×” (kupony wielokrotne),
    rodzaje promocji w grupach z rozwinięciem. Bez migracji. Podetapy: E27.0 docs, E27.1 dane (`savings.py`, `History.savings`),
    E27.2 strona `/oszczednosci`, E27.3 wydanie 0.23.0.
    **E27.0 docs ✅ (1c0272e, 6971a30: decyzja B — kupony ogólne poza sumami). E27.1 dane ✅ (c3a383c; `savings.py`, `History.savings_breakdown`,
    20 nowych testów, pełny zestaw 461 OK, mypy i ruff czyste; haiku-worker, claimcheck bez punktów, verifier REJECT → poprawka asercji
    mypy w testach → potwierdzone przez rodzica). NIEBLOKUJĄCE: `general_coupons_amount` tylko z paragonów `detail_fetched=1`
    (odstępstwo od B, rozsądne); asercja `zero` w teście kuponów ogólnych słaba; brak testu filtra `store`.**
    **E27.2 strona ✅ (a2b3adf, pełny zestaw 465 OK, ruff i mypy czyste)** (`/oszczednosci`: KPI, trend w stosie `build_savings_chart`, ranking kuponów po produkcie, grupy promocji w `<details>`;
    widok w `web/savings.py`, chip „Oszczędności”, 4 testy trasy; Playwright 390 i 1280 px bez przewijania poziomego, konsola czysta;
    demo `~/lidl_dev/savings_demo2` z dopisanymi `ticket_coupons`). Pułapka: przy 90 miesiącach odstęp słupków 6 px zjadał szerokość —
    wykres w stosie ma odstęp 1 px i etykiety co ⌈n/6⌉. Następny: E27.3 (wydanie 0.23.0).
    **E27.3 wydanie ✅ (0.23.0 → poprawka grupowania 0.23.1, 2026-11-04):** simplify (cache `savings_breakdown`, `_next_month`, szablon bez porównania stringa) → code-review, silent-failure-hunter, pr-test-analyzer, security (0 blokujących; poprawione: szum float w `promo_amt`, pusty stan przy „Cała historia”); pełny zestaw 472 OK, ruff i mypy czyste. Na żywo (Ingress): Październik 2026 zgodny z Miesiącami (kupony 311,89 + promocje 54,42 = „Zaoszczędziliśmy” 366,31 zł); cała historia 10 913,95 zł (kupony 7 353,88, promocje 3 560,07; 9,7%); 12 mies. 4 267,42 zł. Pomiar: „Inne” = 67% promocji, ~85% to kody `NNN_…` ze starego formatu paragonu → 0.23.1: kody w jednej pozycji, „N% taniej”/„RABAT N%” → Rabat procentowy, grupa Gratis; „Inne” 1%. Tytuł kuponu dopasowany tylko dla 14 z 1207 wierszy (ticket_coupons są tylko dla nowszych paragonów) — nie do poprawy po stronie widoku. Znane NIEBLOKUJĄCE (doradcze): kupony bez FK do pozycji (dopasowanie po podciągu), słaba asercja `zero`, brak testu filtra `store`/`savings_view`, wspólny podział rabatu z `SavingsKpi`. Pubguard przy 0.23.1 nie zadziałał (brak lokalnego tagu v0.23.0), diff 0.23.0 czysty. E27 zamknięte.
  - **E12 Drobne usprawnienia ekranu Produkty:** (a) miara „Sztuki” mieszała kilogramy ze sztukami — rozdzielić po `items.is_weight`
    (jednostka przy produkcie: kg albo szt.); (b) kaucje w czasie (pobrane/zwrócone) na wykresie obok wydatków; (c) struktura płatności
    (`tickets.payment`) gdy pojawi się więcej niż jedna metoda; (d) przy filtrze na produkt pokazać też liczbę zakupów i średnią cenę
    w wybranym zakresie.

- **E25 Gramatura: E12 (a, b, d) + E18 shrinkflation** (wywiad 2026-10-21, plan `docs/PLAN_E25_gramatura.md`): gramatura z nazwy
  regexem (bez Jev/AI), sekcja „Mniej w opakowaniu” w Cenach, cena za kg/l na wykresie, jednostki kg/szt. w Produktach, kaucje
  w czasie, zakupy i średnia cena przy filtrze. Podetapy: E25.0 docs ✅ (240f754), E25.1 gramatura ✅ (99478f5: `packsize.py`, 34 testy, zestaw 408 OK, mypy czysty; verifier ACCEPT), E25.2 E12 ✅ (0bab1f4: SpendBucket `weight`/`charged`/`refunded`, `build_deposit_chart`, średnia cena i zakupy przy filtrze; zestaw 415 OK, mypy czysty; verifier ACCEPT; wygląd `bars--pair` do sprawdzenia w przeglądarce w E25.4), E25.3 E18 ✅ (5950075: `Shrink`, `History.shrinkflation()`, sekcja „Mniej w opakowaniu” w Cenach, karta ceny za kg/l na wykresie produktu; zestaw 426 OK, mypy czysty; verifier ACCEPT; uwaga: wiersz sekcji nie pokazuje daty przejścia ani ceny półkowej), E25.4 wydanie 0.22.0 ✅ (b8befb1, release v0.22.0 opublikowany, na żywo 0.22.0: Ceny i Produkty 200, konsola bez błędów, `bars--pair` renderuje się; simplify 95af29d, code-review → poprawka ZeroDivisionError dla gramatury 0 w 23315cc; zestaw 429 OK, mypy czysty; „Mniej w opakowaniu” na żywo: 0 przypadków; karta ceny za kg/l na 9 z 17 stron produktów w Cenach — miara przybliżona, może liczyć też produkty ważone). **E25 ZAMKNIĘTE 2026-10-21.**
- **E26 Domknięcie luk E25** (wywiad 2026-10-21, plan `docs/PLAN_E26_luki.md`; user wziął wszystkie 5 luk): (1) produkt na wagę i na sztuki — obie średnie osobno; (2) mnożnik po gramaturze („100 g x2”, „1,5l*6”); (3) shrinkflation: przebieg ≥2 zakupy przed i po; (4) kaucje: legenda + zielony słupek „zwrócone”; (5) cena półkowa w wierszu shrinkflation, `Shrink.spend` usunięte. Podetapy: E26.0 docs ✅ (9a312b4), E26.1 (2)(3)(5) ✅ (8c0d11f: `SHRINK_MIN_RUN`, mnożnik `mult2` w `packsize.py`, cena półkowa w `price_row`, `Shrink.spend` usunięte; zestaw 437 OK, mypy czysty; verifier ACCEPT; NIEBLOKUJĄCE: „Ser 200g x 40%” daje błędny mnożnik 40 → lookahead wykluczający %/,/. po cyfrach do rozważenia, „125gx4” bez spacji nierozpoznane), E26.2 (1)(4) ✅ (8f7f8d7: `SpendBucket.weight_spend/weight_purchases/piece_purchases`, podsumowanie produktu mieszanego z osobnymi średnimi za kg i za szt. + dopisek „bez M zakupów…”, legenda i zielony słupek kaucji; zestaw 439 OK, mypy czysty; verifier APPROVE; NIEBLOKUJĄCE: słaba asercja „3 kg” w `_seed_mixed`, zielony słupek nieweryfikowany wizualnie — do sprawdzenia w dev/na żywo), E26.3 wydanie 0.22.1 ✅ (ec55cce, release v0.22.1 opublikowany, CI zielony — wcześniej czerwony od 0.22.0 przez ruff, naprawione w 0aeb46a; zestaw 441 OK, mypy i ruff czyste; review: poprawiony mnożnik „x 40%”/ułamki i liczenie dni zakupu w progu shrinkflation; security-review bez znalezisk; na żywo 0.22.1: Produkty z legendą i zielonym słupkiem kaucji (76/43 zł), Ceny/Status/Kupony/Paragony 200, konsola bez błędów). **E26 ZAMKNIĘTE 2026-10-21.** Przed zaufaniem sekcji „Mniej w opakowaniu”: sprawdzić ręcznie 2–3 wpisy, gdy się pojawią (na żywo 2026-10-21: 0 wpisów).
  E12(c) płatności zostaje poza zakresem.
- **E28 Biedronka w add-onie „Zakupy (Lidl + Biedronka)”** (wywiad 2026-11-04, plan `docs/PLAN_E28_biedronka.md`; **w toku: E28.0 spike (2026-11-19, `docs/PLAN_E28_0_spike.md`; skrypt `~/dev/biedronka-spike`) — E28.0 + E28.0a ZROBIONE 2026-11-19: endpoint starszych zakupów `transactions/archived/` znaleziony w APK, 22 zakupy 2024-12..2026-10 z EAN w szczegółach (wynik w `docs/PLAN_E28_0_spike.md`); D2 w toku (2026-11-19): krok 1 zrzuty ✅ (`~/dev/biedronka-design-refs`, poza repo), krok 2 Design System ✅ (Artifact https://claude.ai/artifact/FpBQURrSJZKhU9QXDmHxJr), krok 3 makiety ✅ do oceny usera (https://claude.ai/artifact/5Kd6ScKrVxX3i4yVqgcaRv: konto/logowanie, paragon, oszczędzanie, wspólna lista z filtrem sieci); makiety zaakceptowane; krok 4 ✅ (`.chain-biedronka`, `.chain-tag`, `.bdr-saving` w `app.css`, sekcja „Biedronka” w `docs/DESIGN.md`; test_web 100 OK; bez zrzutu Playwright, bo żaden szablon jeszcze nie używa zakresu — wizualna weryfikacja w E28.1). **D2 ZROBIONE 2026-11-19; **E28.1 ZROBIONE 2026-11-19** (plan `docs/PLAN_E28_1.md`; W1 backend d63a831: schemat v8 `tickets.chain` + kopia `.pre-biedronka`, `client/biedronka.py`, `receipt_biedronka.py` (22/22 paragonów z E28.0 zgodne co do grosza), konta z `chain`, routing offset 0/1/≥2 w `service`/`sync`; verifier ACCEPT; W2 UI: wybór sieci w Konta, logowanie w stylu D2 (zrzut Playwright OK, konsola czysta), `daily` rozdziela konta Lidla (kupony) i wszystkie (import), nazwa „Zakupy (Lidl + Biedronka)”, notice MIT; testy 573 OK + 13 pre-existing w `test_leaflet.py` (zależne od daty, jak na main), ruff/mypy czyste; NIEBLOKUJĄCE: nie zweryfikowano migracji na żywej bazie ani importu na żywo — dopiero po wydaniu z E28.2, kopia `history.db` i backup przed wydaniem). **E28.2 ZROBIONE 2026-11-19** (plan `docs/PLAN_E28_2.md`; W1 `c9a184e` backend: `ReceiptFilter.chain`, ceny/podsumowanie miesiąca per sieć, `chain` w `receipts.json`, neutralny prompt kategorii, linia sieci w pushu 1. dnia, verifier ACCEPT; W2 web: `?siec=` w Paragonach (+ znacznik sieci), Cenach, Miesiącach, Rytmie, Oszczędnościach, pigułki tylko przy ≥2 sieciach, Status z nazwą sieci przy koncie; testy 569 OK poza 13 pre-existing w `test_leaflet.py`, ruff/mypy czyste, zrzut Playwright 390 px czysty; mapa Rytmu: sklepy Biedronki bez punktów (lokalizator poza etapem). **WYDANE jako 1.3.0 2026-11-19** (simplify → code-review + silent-failure-hunter/pr-test-analyzer/security → poprawki `de9bbce` → release commit, tag `v1.3.0` non-draft; 585 passed + 13 pre-existing w `test_leaflet.py`; backup add-onu `e6936f1c`; na żywo: wersja 1.3.0, Paragony z danymi, konsola czysta, filtr sieci ukryty przy jednej sieci, migracja v8 zadziałała; import Biedronki zweryfikowany na żywo 2026-11-19 po zalogowaniu usera: 22 paragony z `transactions/archived/` (2026-05..10, z pozycjami), pigułki sieci i `?siec=biedronka` działają, konsola czysta; nadal niezweryfikowane: rotacja tokenu/426). **E28.3 ZROBIONE 2026-11-19** (plan `docs/PLAN_E28_3.md`; Budżet 0.77.0 wydany: tag `v0.77.0` non-draft, commity `ff67f12`/`041ba95`/`22b6b4d`/`54436a4`, 1478 testów; paragony dopasowane po sieci (`chain`), logo sieci + link „paragon” przy transakcji; na żywo: wersja 0.77.0, transakcje Biedronki z logo, trasa `/paragony/b:<id>` w panelu Lidla działa, konsola czysta, 390 px OK; UWAGA: link `/app/f0987e0f_lidl/paragony/<id>` w iframe HA ląduje na stronie głównej panelu Lidla (jak dla Lidla); logo Biedronki to PNG 16×16 w SVG — wyjątek zatwierdzony przez usera). **E28.4 w toku (plan `docs/PLAN_E28_4.md`, wydanie 1.4.0): E28.4.0 docs ✅ (3e72330), E28.4.1 ✅ (2026-11-19, 81d037e: schemat v9 `chain_pairs` + kopia `.pre-chain-pairs`, `chain_pairs.propose` w hooku `after_import` przy ≥2 sieciach, auto-EAN `b:<EAN>`→`n:<EAN>`, propozycje AI Biedronka→Lidl; zestaw 583 OK, ruff/mypy czyste; claimcheck 0/8 flag, verifier ACCEPT; NIEBLOKUJĄCE: `chain_pair_decide` approve nie waliduje `lidl_id` względem katalogu → walidacja w trasie web E28.4.2, test hooka przy błędzie propose bez asercji). E28.4.2 ✅ (2026-11-19, 4ccb68f; zrobione bez workera, bo wymagało weryfikacji wizualnej: `web/chains.py`, trasy `/sieci`, `/sieci/szukaj`, `/sieci/para` z walidacją produktu Lidla i znanego produktu Biedronki, szablony `chains.html`/`_chains_body.html`/`_chains_search.html`, chip „Sieci” przy ≥2 sieciach, regex głębokiego linku +`/sieci`; zestaw 592 OK, ruff/mypy czyste; Playwright 390 i 1280 px na demo `~/lidl_dev/sieci_demo`, konsola czysta, wyszukiwarka i „Wybierz” działają; pułapka: `hx-trigger … from:find input` łapało ukryty input — w Sieci `input[type=search]`; ten sam wzorzec stoi w `_countries_body.html:59` (Kraje), do sprawdzenia osobno; para EAN po cofnięciu = odrzucona na stałe, bez „Cofnij”). E28.4.3 ✅ (2026-11-19, a7cadac; `sonnet-worker` + poprawka po REJECT verifiera: `web/chains.py::compare`/`comparison_view`, `History.chain_price_rows`, `PlPrice` +`paid`,`chain`, sekcja „Porównanie” w `/sieci` z `?kat=`; para ważone↔sztuki = nieporównywalna → „Bez ceny” (REJECT: fałszywa oszczędność zł/kg vs zł/szt, poprawione + test); zestaw 600 OK, ruff/mypy czyste; NIEBLOKUJĄCE: `comparison_view` liczone przy każdym renderze `/sieci` (zmierzyć koszt na żywo); NIEZWERYFIKOWANE: wizualnie 390/1280 px — zrobić w E28.4.4 na żywo; claimcheck bez punktów). E28.4.4 ✅ **WYDANE jako 1.4.0 2026-11-19** (simplify `2e1b027` → code-review + silent-failure-hunter + pr-test-analyzer + security → poprawki `db3c114` → release `a202424`, tag `v1.4.0` non-draft; 602 passed (bez `test_leaflet.py`), ruff/mypy czyste, pubguard 0 flag; backup add-onu `16cdc634`; na żywo: wersja 1.4.0, `/sieci` przez Ingress 1280 i 390 px, konsola czysta; poprawki z review: para o różnych/jednostronnych gramaturach = „Bez ceny” (nie cena za sztukę), produkty pominięte w odpowiedzi AI dostają pusty wiersz `proposed` (nie są wysyłane ponownie); odstępstwo od spec: ważone↔sztuki i jednostronna gramatura = nieporównywalne (pieniądze). **POMIAR na żywo po aktualizacji:** par EAN 0, propozycji AI 0 (import jeszcze nie biegł po aktualizacji — propozycje pojawią się po najbliższym imporcie, wymagają klucza modelu), 50 kart do ręcznego parowania (limit `UNPAIRED_LIMIT`); odsetek objętych wydatków: brak par = 0%. NIEZWERYFIKOWANE na prawdziwych danych: zatwierdzenie 2–3 par i kwoty porównania (wybór równoważnych produktów to decyzja usera). Doradcze do ewentualnego E28.4.5/uwag: ciche ignorowanie złej akcji w `/sieci/para` (200 bez komunikatu), KeyRejected nie trafia do Statusu, brak limitu kart `proposed`, `?kat=` gubiony po htmx, para EAN odrzucona bez „Cofnij”, wyszukiwarka bez fallbacku non-htmx, `ean_matches` bez filtra katalogu 365 d, uogólnienie `pairs`↔`chain_pairs`, jeden upsert w `chain_pair_decide`, cache `has_chains`; poboczne: `hx-trigger … from:find input` w `_countries_body.html:59` (Kraje). **E28.4 ZROBIONE.** Następny: E28.5 (oszczędzanie, 1.5.0 — wywiad `grill-me` przed planem).**).
  Cel: pełny obraz wydatków z obu sieci; część transakcyjna (paragony, kategorie, ceny, Miesiące, Rytm, Status, `receipts.json`)
  tożsama z Lidlem, filtr `?siec=`; osobny design Biedronki tylko dla jej sekcji + akcent sieci we wspólnych widokach.
  Źródło: Przemko92/home-assistant-mojabiedronka (MIT) — API `api.prod.biedronka.cloud/api/v7`, Keycloak `cma20`, e-paragon JSON z EAN.
  Podetapy: E28.0 spike na żywo (login robi user) → D2 design Biedronki → E28.1 konta+import → E28.2 widoki z filtrem (0.24.0) →
  E28.3 Budżet (logo sieci + link do paragonu przy transakcji, obie sieci) → E28.4 porównanie cen (EAN + podobne przez AI, 1.4.0, plan `docs/PLAN_E28_4.md`) →
  E28.5 oszczędzanie (vouchery, oferty, auto-Shakeomat opcjonalny + przycisk; bez naklejek; 1.5.0; **WYDANE jako 1.5.0 2026-11-19**, plan `docs/PLAN_E28_5.md`: 5.0 spike GET → 5.1 odczyt+model → 5.2 zakładka → 5.3 push → 5.4 Shakeomat → 5.5 wydanie; simplify `de4cfc6` → code-review + silent-failure-hunter + pr-test-analyzer + security → poprawki `eb64565` → release `e986eb1`, tag `v1.5.0` non-draft; 639 passed (bez `test_leaflet.py`), ruff/mypy czyste, pubguard 0 flag; backup add-onu `bf388e72`; na żywo: wersja 1.5.0, zakładka „Oszczędzanie” przez Ingress, konsola czysta, start bez błędów. Poprawki z review: nieznany kształt API = błąd części (stare wiersze zostają), migawka odświeżana przed Shakeomatem, krok Shakeomatu i linia Biedronki nie zatrzymują porannego przebiegu, `offer_id` kodowany w URL. **NIEZWERYFIKOWANE na żywo:** migawka jest pusta do najbliższego importu z `after_import` (poranny 07:00 albo „Sprawdź teraz”) — wtedy user porównuje vouchery/oferty/daty z aplikacją Moja Biedronka (kryterium sukcesu); kształt vouchera nigdy nie widziany; `reveal-and-activate` nieużyte (opcja auto off; auto włączać dopiero po potwierdzeniu, że przycisk robi to samo co aplikacja). Doradcze bez poprawki: CSRF jak w innych POST, błędy Shakeomatu nie tworzą Problemu/alertu w Statusie, `auth` nie oznaczane w błędach migawki, wpisy `sync/error` zasłaniają „ostatni import”, panel bez wieku migawki, scalenie `Saving`/`SavedSaving`, `_migrate_vN` powtarzane). Propozycje poza E28: P1–P3 w planie.

## Propozycje po E28 (2026-11-20)

Pomysły, nie zatwierdzone etapy — każdy wymaga wywiadu (`grill-me`) przed startem, kolejność z użytkownikiem.

- **E28.6 Domknięcie uwag E28.4/E28.5** (**wywiad ✅ 2026-11-20, plan `docs/PLAN_E28_6.md`**: podetap A poprawki
  — haiku-worker, B mapa Biedronki przez Nominatim — ja; jedno wydanie 1.5.1; `KeyRejected` już jest Problemem, więc
  odpada; błędy Shakeomatu = warn bez pusha; bez bramki weryfikacji E28.5 — punkty zależne od niej → E28.6b).
  **E28.6.1 podetap A ✅ 2026-11-20 (ed3090d):** haiku-worker + dokończenie punktu 6 przeze mnie; wiek migawki bez migracji — `chain_savings.refresh`
  loguje zdarzenie `savings/ok`, panel czyta ostatnie (`_savings_fetched`); zestaw 650 OK (bez `test_leaflet.py`), ruff czyste, mypy 59 = baza `main`;
  claimcheck 0/7, verifier APPROVE (poprawka: zdublowany fakt Shakeomat w Statusie). NIEBLOKUJĄCE: złe `lidl_art_id` przy approve nadal po cichu 200.
  **E28.6.2 podetap B ✅ 2026-11-20 (404d8f1, zrobiony przeze mnie):** `geo.refresh_store_geo_biedronka` (Nominatim, zapytanie strukturalne
  ulica/kod/miasto, ≤1/s, generyczny User-Agent, timeout; brak trafienia/adresu = NULL, błąd sieci = ponowienie jutro), `refresh_all_store_geo`
  w `daily.py` i starcie `web/app.py` (błąd jednego źródła nie blokuje drugiego), `StoreStats.chain`, punkty Biedronki w kolorze `.chain-biedronka`
  na mapie Rytmu. Żywa baza (odczyt): kody Biedronki 4-cyfrowe, Lidla `PLxxxx` — bez kolizji, więc bez migracji v11; jeden sklep ma adres `---`
  (zapis NULL). Zestaw 653 OK (bez `test_leaflet.py`), ruff/mypy czyste; Playwright 390/1280 na demo: punkt koralowy Biedronki + niebieskie Lidla, konsola czysta.
  NIEZWERYFIKOWANE na żywo: trafność Nominatim dla 8 sklepów Biedronki (ręcznie 2–3 punkty vs adres po wydaniu).
  **E28.6.3 ✅ WYDANE jako 1.5.1 2026-11-20** (simplify → code-review + silent-failure-hunter + pr-test-analyzer + security → poprawki `1ebb7e0` → release `bda6706`, tag `v1.5.1` non-draft; 656 passed + 1 poprawiony po pełnym przebiegu (bez `test_leaflet.py`), ruff/mypy czyste, pubguard 0 flag).
  Poprawki z review: migracja v11 kasuje puste punkty Biedronki z 1.5.0 (blokowały geokodowanie — `known` w `biedronka_stores_without_geo`), zła odpowiedź Nominatim = bez zapisu (ponowienie jutro), usuwany przedrostek ulicy (`ul.`/`al.`/`pl.`/`os.`) i pusty kod pocztowy, `_geo_lock` (start + poranny przebieg nie geokodują naraz), wspólna stała SQL pary.
  Na żywo: wersja 1.5.1 (Supervisor + stopka), start bez ERROR, `/rytm`: 10 punktów, w tym 4 Biedronki ze współrzędnymi (z 8 sklepów; reszta bez adresu/trafienia albo jeszcze w kolejce). NIEZWERYFIKOWANE: trafność 2–3 punktów vs adres (robi user na mapie).
  NIEBLOKUJĄCE z review (poza 1.5.1): klucz `store_geo` tylko po `code` (konwencja formatów, nie schemat), wiek migawki z dziennika (`fetched_at` w migawce), Shakeomat warn nie znika po późniejszym sukcesie, `chain_pair_decide` ignoruje wynik (cichy no-op), brak testu trasy `_savings_fetched`, jeden zły sklep przerywa przebieg geokodowania.
  **1.5.2 ✅ WYDANE 2026-11-20 (poprawka znaku rabatu Biedronki, commity `e95905c`/release):** `receipt_biedronka` zapisywał `items.discount` dodatni, reszta kodu zakłada ujemny jak Lidl → oszczędności miesiąca −495 zł i zawyżona cena po rabacie. Parser `-abs(...)`, migracja v12 negująca pozycje `chain='biedronka'` (kopia `.pre-bdr-discount`); 658 passed (bez `test_leaflet.py`), ruff/mypy czyste, pubguard 0 flag. Pułapka: `code-review low` zwrócił pusty wynik po 6 s — diff przejrzany ręcznie. Na żywo: v12, Biedronka suma rabatów −495,62 (126 pozycji), Lidl bez zmian (−11182,34), `/miesiace?siec=biedronka` „Zaoszczędziliśmy 13,57 zł”, konsola czysta. NIEBLOKUJĄCE: `tickets.savings` Biedronki nadal 0 (API listy go nie podaje).
  E28.6b (punkty zależne od weryfikacji E28.5 na żywo) — po porównaniu migawki z aplikacją Moja Biedronka.
- **E29 Ceny półkowe Biedronki** (dawne P2; **wywiad ✅ 2026-11-21, plan `docs/PLAN_E29_ceny_polkowe.md`**, wydanie 1.7.0):
  `products/price/{sklep}/{ean}` (cena, regularna, Omnibus) → push `lidl-obserwowane` o promocji obserwowanych (cena < Omnibus)
  + kolumna „dziś na półce” w `/sieci`; EAN = gwiazdka E15 ∪ zatwierdzone pary; jeden sklep wybierany z listy w panelu;
  odczyt raz dziennie w porannym przebiegu. Podetapy: E29.0 docs → E29.1 spike GET (bramka) → E29.2 backend (schemat v13,
  `shelf_prices.py`) → E29.3 poranny przebieg + push → E29.4 panel (Konta, `/sieci`) → E29.5 wydanie 1.7.0.
  Stan: E29.0 ✅ (docs), E29.1 ✅ (spike, bramka zaliczona — wynik w planie), E29.2 ✅ (backend, commit `17fd242`: `product_price`,
  schemat v13 `shelf_prices`+`settings`, `shelf_prices.py` targets/parse_price/refresh; pytest 702 passed, ruff+mypy zielone,
  verifier APPROVE), E29.3 ✅ (commit `3fb5c28`: krok „ceny” w porannym przebiegu przed kuponami, `parse_promo_end`/`shelf_offers`/`refresh_morning`,
  linia Biedronki w `compose_watched`, klucz `bs:<ean>:<koniec|cena>`, `LidlPlusAuthError` → event `shelf/error`; pytest 723 passed, ruff+mypy zielone,
  verifier APPROVE; NIEBLOKUJĄCE: brak testu nieudanego pushu z linią Biedronki), E29.4 ✅ (panel: osobna zakładka „Ceny półkowe” (`/polka`, Ustawienia) — wybór sklepu z paragonów, status, „Sprawdź teraz”; kolumna „Dziś na półce” w `/sieci`; pytest 730 passed, ruff+mypy zielone, Playwright 390/1280 bez błędów konsoli), E29.5 ✅ (wydanie 1.7.0 2026-11-21, `v1.7.0`, pytest 735 passed, pubguard 0, backup add-onu `a5c8c0f1`; historię docs przepisano na kod `0001`).
  Test cen z aplikacją Moja Biedronka (kryterium sukcesu E29) zamknięty przez usera 2026-11-21 (bez zapisanych szczegółów wyniku). E29 ✅.
- **E30 Dostępność produktu w sklepie (w toku, plan `docs/PLAN_E30_dostepnosc.md`; podetapy E30.0 docs → E30.1 spike stock (bramka A/B) → E30.2 backend stanu (v14) → E30.3 push+panel → E30.4 porządki E29 → E30.5 wydanie 1.8.0; baza diffu `2057fed`):**
  Stan: E30.0 ✅ (docs, `13085d1`), E30.1 ✅ (spike stanu 2026-11-21: `products/stock/{sklep}/{ean}/` → `coverage` int 0–3, 404 dla nieznanego EAN/sklepu; POST okolica → lista sklepów z `coverage` 0/3; bramka zaliczona → ścieżka A; mapowanie 0=brak, 1–2=mało, 3=jest **do potwierdzenia w aplikacji** — EAN `5907439112128` w sklepie `6715` ma 2), E30.2 ✅ (`33b4974`: `product_stock`, schemat v14 `shelf_prices.stock` + kopia `.pre-stock`, `parse_stock`, odczyt stanu w `refresh`, `back_in_stock`; verifier APPROVE), E30.3 ✅ (`4287898`: kolejka `shelf_back_pending` w `settings`, `compose_watched(back=)`, dopisek „brak na półce”, znacznik w `/sieci`; pytest 790 passed + 13 znanych czerwonych w `tests/test_leaflet.py` — te same na `main` sprzed E30, do osobnego zbadania; ruff+mypy zielone; verifier APPROVE; NIEBLOKUJĄCE: pending nieobserwowanych EAN-ów zostaje w `settings`, gdy brak innej wiadomości; komórka `/sieci` dla `stock=yes` bez ceny pokazuje tylko odczyt). E30.4 ✅ (`f163299`: zamek `shelf_lock` na odczyt ręczny i poranny → `?m=shelf_busy`, `History.product_names`, `promo_to` ISO z `parse_promo_end` + fallback, `refresh_morning` None → zdarzenie `shelf` poziom `warn` (CHECK w `events` nie dopuszcza `info`), pending nieobserwowanych czyszczony także bez wiadomości i gdy nic nie jest obserwowane, `/sieci` „jest” dla `yes` bez ceny; pytest 800 passed + 13 znanych czerwonych w `test_leaflet`; ruff+mypy zielone; verifier APPROVE). E30.5 ✅ (wydanie 1.8.0 2026-11-21, `f5f76a6`, tag v1.8.0 niebędący draftem; simplify `584fec0`, fix review `41b107c`; pytest 787 passed bez `test_leaflet` (13 znanych czerwonych), ruff+mypy zielone, security brak znalezisk, pubguard 0; na żywo: wersja 1.8.0, /polka „Ostatni odczyt”, /sieci bez przewijania 390/1280; odczyt 0 s = brak obserwowanych/zatwierdzonych produktów, stan półki na żywych danych **niezweryfikowany**). OTWARTE: obserwować produkt Biedronki i potwierdzić mapowanie `coverage` (EAN `5907439112128`, sklep `6715`: 2 → „mało”?) w aplikacji Moja Biedronka; 13 czerwonych `test_leaflet`; `test_web` częściowo wisi na obciążonym hoście; uwagi doradcze review: cichy reset kolejki „wróciło” przy odznaczeniu, area logu `daily` vs `shelf`, `check_shelf` bez `log_event` przy CannotConnect, `parse_stock` tylko ścisły int. add-on czyta dziś tylko cenę (`products/price/{sklep}/{ean}/`);
  404 = „pominięty”, bez rozróżnienia „sklep nie ma produktu” / „chwilowy brak”. Kroki: (1) spike: surowa odpowiedź API dla kilku EAN-ów
  w wybranym sklepie, w tym 404 — czy jest pole dostępności/stanu (bramka: bez pola etap odpada, zostaje opis 404 w panelu);
  (2) jeśli jest: zapis w `shelf_prices` (migracja v14, kopia `.pre-*`), znacznik „brak na półce” w `/sieci` i w push, bez fałszywych ofert
  dla produktu niedostępnego; (3) testy, Playwright 390/1280, wydanie 1.8.0. Wywiad (`grill-me`) i plan `docs/PLAN_E30_dostepnosc.md` przed kodem.
  Rollback: wersja poprzednia + backup add-onu.
  Do rozważenia razem z E30 (z review E29, niekrytyczne): blokada/zadanie w tle dla `/polka/sprawdz`, `_shelf_fresh` bez zapytania na ofertę,
  kolumna `promo_to` (parsować albo usunąć), cichy `None` z `refresh_morning`.
- **E31 Wspólna wyszukiwarka (w toku, plan `docs/PLAN_E31_wyszukiwarka.md`; podetapy E31.0 docs → E31.1 spike (Biedronka `products/search`, Lidl `lidl.pl/q/api/search`, licencja logotypów; bramka A/B) → E31.2 backend `search.py` → E31.3 UI (pole w nagłówku, `/szukaj`, logo sieci, stan na żądanie) → E31.4 wydanie 1.9.0):**
  Cel: jedno pole „Szukaj” w nagłówku; wyniki z paragonów, produktów, katalogu Biedronki i Lidla, kuponów i ofert, każdy z logo sieci i
  znacznikiem „kupowane N× · ostatnio dd.mm · cena”; stan półki Biedronki i cena na żądanie po kliknięciu (2 zapytania, bez obserwowania).
  Stan: E31.0 ✅ (docs, `d74964f`: plan, ROADMAP, `CONTEXT.md`); E31.1 spike ✅ 2026-11-21 (wynik w PLAN_E31: Biedronka search = nazwa+SAP bez EAN/ceny → bramka B; Lidl search = głównie non-food, żywność bez ceny; logotypy: własne znaczki); decyzje usera: Biedronka nazwy+cena gdy znany EAN, Lidl tylko oferty/gazetka/paragony, własne znaczki zamiast logo, bez OFF; E31.2 ✅ 2026-11-21 (`e8da7d5` plan Wykonawca, `1ce81d5` kod; `haiku-worker` + verifier APPROVE: `search.py` — `SearchHit`, czysta `search_all` (bought/offer/promo/coupon/catalog, dedup po EAN/kodzie/nazwie), `BiedronkaSearchCache` TTL 10 min; `BiedronkaApi.product_search`; `History.coupons_active`; ruff/mypy czyste, 254 testów OK (search, biedronka_client, history, web). NIEBLOKUJĄCE: SearchHit bez pola rabatu kuponu, promo filtrowane też po starcie, dedup katalogu po `_plain`, dwie oferty o tym samym kluczu nie łączone); E31.3 ✅ 2026-11-21 (`f9e24b0` plan Wykonawca, `556029b` kod; `haiku-worker` (przerwany limitem tur, dokończone przeze mnie) + verifier APPROVE: `web/search_view.py`, trasy `GET /szukaj` (strona + htmx, zdalne nazwy Biedronki tylko z przycisku przez `BiedronkaSearchCache`), `GET /szukaj/stan/{ean}` (tylko znany EAN, `shelf_lock`, `parse_price`/`parse_stock`), `POST /szukaj/obserwuj` (`b:<EAN>`/kod Lidla), pole `id="szukaj"` w pasku, znaczniki `.chain-tag`; poprawki własne: mypy `price.price` None, pole szukania pod nazwą na ≤520 px, duplikat „Kupowane”; `test_web` 130 OK, ruff/mypy czyste; Playwright 390/1280 px na demo: brak przewijania poziomego, htmx na żywo działa, konsola czysta; NIEZWERYFIKOWANE wizualnie: „Stan w sklepie”, gwiazdka i przycisk katalogu Biedronki (demo bez konta/EAN — pokrywają je testy z atrapą API) → sprawdzić na żywo w E31.4); E31.4 ✅ **WYDANE jako 1.9.0 2026-11-21** (simplify `e5843de` → code-review + silent-failure-hunter + pr-test-analyzer + security → poprawki `a806283` → release `98a05cf`, tag `v1.9.0` non-draft; 808 passed (bez `test_leaflet.py`), ruff/mypy czyste, pubguard 0 flag; poprawki z review: gwiazdka dla `n:<EAN>` (wcześniej 400), nazwy zastępcze bez gwiazdki, logi + komunikat o wygasłej sesji w `/szukaj`, testy tras; na żywo 1.9.0: pole w pasku, `/szukaj?q=masło` 19 trafień Lidla, przycisk katalogu +10 Biedronki, „Stan w sklepie” (EAN 5907180330505: 0,99 zł, na półce jest; nieznany EAN 404), gwiazdka włącz/wyłącz 200, 390 px bez przewijania poziomego, konsola bez błędów poza celowym 404; doradcze: `known_eans` liczy `ranking()`+`savings_list()` przy każdym kliknięciu stanu/gwiazdki, handlery `/szukaj*` wołają sync sqlite w pętli zdarzeń, brak limitu kluczy `BiedronkaSearchCache`, `EAN_RE` 8–14 vs `shelf_prices._EAN_RE` 8–13, `chain_savings._bdr_slugs` prywatny, brak `Vary: HX-Request`). **E31 ZAMKNIĘTE.** Rollback: `git revert` commitu etapu, brak migracji schematu; wydanie: poprzedni tag v1.8.0.
- **E32 Zewnętrzna baza produktów (Open Food Facts) dla par Biedronka ↔ Lidl** (pytanie usera 2026-11-21, plan `docs/PLAN_E32_off.md`): E32.0 spike ✅ 2026-11-21 — bramka B: katalogi OFF z tagiem sklepu pokrywają ~2% własnych EAN-ów (Lidl PL tylko 171 pozycji), wspólnych EAN-ów obu sieci 3; odpytanie po EAN-ie: 56% wydatków Biedronki, 77% Lidla (z kategorią+gramaturą 27%/63%); 602 produkty Lidla (16 tys. zł) bez EAN. Rekomendacja: bez importu katalogu; opcjonalnie wzbogacić prompt AI `chain_pairs` danymi OFF po EAN-ie (pomiar przed decyzją). E32.1 pomiar (OFF w prompcie AI) PRZERWANY przez usera 2026-11-21 bez wyniku (dostawcy LLM niedostępni, `docs/POMIAR_off_pary.md`); w zamian jednorazowe parowanie ręczne: +4 zatwierdzone pary, 25 już było, 11 słabych tylko w pliku. **E32 ZAMKNIĘTE bez zmian w kodzie** (bez importu OFF).
- **P3 Gazetka Biedronki:** API jej nie daje → publiczna gazetka + AI jak w E4; najpierw rozpoznanie źródła i pomiar
  kosztu limitów freellmapi (skill `pomiar`); bez tego odpada.

## Ryzyka

Regulamin Lidla (ryzyko blokady konta), zmiany API i `App-Version`, rotacja refresh tokenu (utrata = ponowne
logowanie), jakość dopasowań nazw skróconych. Awaryjnie: analiza aplikacji (APK).

Tokeny sesji są w `/data/accounts/` i wchodzą do kopii zapasowych add-onu — kopie traktować jak dane poufne
(unieważnienie: wylogowanie urządzeń / zmiana hasła w Lidl Plus).

- **E34 Kaufland, pełna parzystość z Lidlem, paragony w Budżecie** (wywiad 2026-12-31, `docs/ROADMAP_E34_kaufland.md`;
  K1 i K2 na żywo jako Zakupy 1.15.0, przed nami K3 kupony i K4 oferty). Ma pierwszeństwo przed E33.
- **E33 Rossmann (kolejna sieć po Lidlu i Biedronce)** (wywiad 2026-12-15, plan `docs/PLAN_E33_rossmann.md`; **w toku: E33.0 spike**):
  wybór na podstawie wydatków z Budżetu.
  Zakres tylko spike z bramką; dalsze etapy po wyniku i osobnej decyzji usera.

## Dług z review (2026-11-21)
Plan i etapy D0–D5 (CI zielone, ciche porażki, testy, wydajność/migracja v15, wydanie 1.9.1): `docs/ROADMAP_dlug.md`.
