# Changelog

## 1.18.0

- Oferta tygodnia Kauflanda: promocje na nasze produkty z publicznej strony sklepu (bez konta). Sklep bierzemy z najczęstszych paragonów Kauflanda. Promocje są w wyszukiwarce z siecią Kaufland i w porannych powiadomieniach z dopiskiem „(Kaufland)”; gdy są tylko promocje Kauflanda, tytuł to „Zakupy: …”.
- Kupony Kauflanda z bieżącej listy są w wyszukiwarce z siecią Kaufland.
- Powiadomienie o obserwowanych produktach z samym Kauflandem otwiera zakładkę Kauflanda.
- Nic nie jest aktywowane w Kauflandzie automatycznie.

## 1.17.0

- „Kupony” dzielą się najpierw na sklepy (Lidl, Biedronka, Kaufland), a dopiero niżej na osoby. Konto Biedronki nie ma już pustej karty kuponów.
- Kauflanda ma własną stronę w swoim stylu: każdy kupon to karta z plakietką rabatu i przyciskiem „Aktywuj” na całą szerokość, „Tylko dzisiaj” przy kuponach kończących się dziś. Przy jednym koncie lista jest od razu otwarta.

## 1.16.1

- Zakładka „Kupony”: na wąskim ekranie karty kont układają się w kilka rzędów i nazwy z siecią nie nachodzą na siebie.

## 1.16.0

- Kupony Kauflanda w zakładce „Kupony”: karta konta pokazuje je raz dziennie (przy porannym przebiegu), a kupony na produkty, które były na paragonach, stoją na górze ze znacznikiem „kupujesz”.
- Kupony Kauflanda aktywuje się tylko przyciskiem „Aktywuj” — także przy włączonej automatycznej aktywacji. Kupony płatne punktami nie są pokazywane ani aktywowane.
- Kupony Kauflanda nie wchodzą do porannego powiadomienia o kuponach, oceny „którą kartę zeskanować”, skuteczności kuponów ani wyszukiwarki; kupon na obserwowany produkt trafia do osobnego powiadomienia o obserwowanych. W „Efekcie kuponów” kwota promocji nie obejmuje teraz rabatów z paragonów Kauflanda.
- Paragony Kauflanda są raz pobierane ponownie (numer artykułu do dopasowania kuponów); przed tym powstaje kopia bazy `.pre-kaufland-itemno`.
- Zakładka „Sieci”: znacznik sieci w tabeli porównania nie łamie się w środku słowa.

## 1.15.0

- Zakładka „Sieci” porównuje ceny trzech sieci: Lidla, Biedronki i Kauflanda. Wystarczą paragony Lidla i jednej z pozostałych.
- Porównanie ma jeden wiersz na produkt Lidla: sparowane z nim produkty Biedronki i Kauflanda stoją obok siebie, a dwa produkty tej samej sieci liczą się razem. Biedronka i Kaufland porównują się więc przez odpowiednik w Lidlu.
- Produkty Kauflanda można parować (ten sam EAN, propozycje AI, ręcznie). Zapisane pary zostają bez zmian.
- „Bez ceny” pokazuje sieć i powód (brak zakupów albo nieporównywalna waga/opakowanie); przy kilku produktach Biedronki w wierszu cena z półki ma nazwę produktu.

## 1.14.1

- Kaufland: alkohole (linie z gwiazdką na wydruku) trafiają do swojego działu. Zapisane paragony Kauflanda są raz pobierane ponownie; przed tym powstaje kopia bazy `.pre-kaufland-dept`.

## 1.14.0

- Konto Kaufland: logowanie w przeglądarce (PKCE, także przez Google) i import paragonów, z działami, rabatami i punktami XTRA na paragonie.
- Paragony Kauflanda są w historii, filtrze sieci, miesiącach, rytmie (mapa sklepów), wyszukiwarce produktów i podziale dla Budżetu. Porównanie sieci nadal dotyczy Lidla i Biedronki.
- Nazwa add-onu to teraz „Zakupy”.

## 1.13.1

- Encja „Ostatni udany import” odświeża się co godzinę także przy ustawionych krajach dodatkowych.

## 1.13.0

- Nowa encja `sensor.zakupy_last_ok` („Ostatni udany import”) z czasem ostatniego udanego importu paragonów; wymaga brokera MQTT.

## 1.12.3

- Ikona w pasku bocznym HA: `fav:lidl` (własny zestaw ikon z `/local/fav-icons.js`) zamiast `mdi:cart-outline`; bez tego zestawu pozycja menu nie ma ikony.

## 1.12.2

- Kody GTIN-14 z wiodącym zerem z paragonów są traktowane jak EAN-13; inne kody poza 8–13 cyfr są liczone i logowane zamiast cichego pominięcia.
- Wewnętrznie: jedna pętla harmonogramu (dzienna i tygodniowa), wspólny parser dat (daty z czasem w wyszukiwarce), testy granic kodu sklepu i EAN.

## 1.12.1

- Hartowanie API i feedu (E6c, dług z przeglądu 1.12.0): pobieranie feedu Frisco ma limit 150 MiB (sprawdzany po `Content-Length`
  i w trakcie strumieniowania); feed bez produktów jest błędem w dzienniku (`catalog`), a nie „ok”, i nie zastępuje katalogu;
  dziennik zawiera teraz też treść błędu (`detail`).
- `POST /api/v1/shelf`: `store` musi być kodem sklepu (1–32 znaki: litery, cyfry, `_`, `-`), inaczej 400 z komunikatem
  `store: …` (wcześniej każdy tekst trafiał dalej).
- Ingest paragonów: kod Biedronki `b:<EAN>` ma 8–13 cyfr, jak w zleceniach półkowych (14-cyfrowe GTIN-14 są pomijane).

## 1.12.0

- Zlecenia cen półkowych po EAN (E6b.3b, dla Diety): `POST /api/v1/shelf` (`{"eans": [...], "store": "..."}`, 1–100 EAN-ów) odpowiada
  202 i odczytuje ceny w tle pod tym samym zamkiem co poranny odczyt; 409 `no_store`/`no_account`/`busy`. Łagodne tempo: zapytanie
  próbne, partie po 20 EAN-ów, 1 s w partii i 10 s między partiami; 429 albo błąd sesji przerywa zlecenie. Świeże (≤7 dni) i „brak
  w Biedronce” (HTTP 404, ≤30 dni) EAN-y są pomijane. Schemat bazy v17: tabela `shelf_absent` (kopia `history.db.pre-absent`).
  `GET /api/v1/shelf` zwraca dodatkowo `absent`.
- Katalog cen (E6b.1): schemat bazy v16 (tabele `catalog_products` i `catalog_obs`, kopia `history.db.pre-catalog`
  przed migracją). Ceny jednostkowe po rabacie z paragonów (EAN Biedronki, kod Lidla) i z publicznego feedu Frisco
  (co niedzielę o 03:00 albo `POST /api/v1/catalog/frisco/refresh`) są dopisywane tylko przy zmianie ceny.
- Backfill katalogu z paragonów przy starcie: jedna transakcja (393 s → 0,2 s na kopii żywej bazy) i tylko przy pustym katalogu.
  Feed Frisco: jedna transakcja, produkt z błędnymi danymi jest pomijany i liczony w dzienniku. Zlecenie cen: błędny kształt
  odpowiedzi na zapytaniu próbnym przerywa zlecenie, EAN bez ceny trafia na listę „brak” (ponowienie po 30 dniach).
- `GET /api/v1/catalog?since=&source=&history=1` i `GET /api/v1/shelf` (cache cen półkowych połączony z katalogiem po EAN), token Bearer jak
  przy `/api/v1/purchases`. Bez zmian w interfejsie; ceny półkowe (`shelf_prices`) działają jak dotąd.

## 1.11.0

- `GET /api/v1/purchases`: nowe pola `unit_price` (mediana ceny za sztukę/kg po rabacie, w jednej jednostce — tej z ostatniego
  paragonu), `last_unit_price` i `is_weight`; `null` bez pozycji o ilości > 0 i dodatniej cenie. Dla kosztu planu w Diecie 0.3.0.
- Bez zmiany schematu bazy i bez zmian w interfejsie.

## 1.10.0

- Most do add-onu Dieta: `GET /api/v1/purchases?months=12` zwraca agregat zakupów per produkt (kod po moście nazw,
  nazwy, liczba zakupów, wydatek po rabacie, daty, kategoria). Dostęp tokenem Bearer z nowej opcji `api_token`
  (puste = API wyłączone, 503), poza Ingressem; reszta tras nadal tylko przez Ingress. Odrzucone próby trafiają do logu.
- Bez zmiany schematu bazy i bez zmian w interfejsie.

## 1.9.3

- Shakeomat: wylosowana oferta trafia na listę ofert. Odsłonięty Shakeomat zostaje w karuzeli Biedronki z typem
  Shakeomatu, więc parser brał go za nieodsłonięty kafelek; teraz rozpoznaje go jako zwykłą ofertę.
- Ceny podawane przez Biedronkę jako tekst („2.49”, „2,49 zł”) są czytane; wynik Shakeomatu i oferty mają cenę.
- Oferty z Shakeomatu mają odznakę „Shakeomat”.
- Zakładka Biedronki przeniesiona z Oszczędności do działu Kupony (sekcje Lidl i Biedronka); tytuł „Kupony Biedronki”.
  Oszczędności zostają historią oszczędności. Adres zakładki bez zmiany.
- Bez zmiany schematu bazy.

## 1.9.2

- Shakeomat: po kliknięciu „Odsłoń teraz” ta sama karta pokazuje wynik („Wylosowano: nazwa — cena, do daty”).
  Wynik dnia jest zapisany, więc zostaje po przeładowaniu strony; poranne powiadomienie też nazywa ofertę.
- Komunikat po ponownym kliknięciu (błąd 409) mówi, że Shakeomat jest już odsłonięty albo jeszcze niedostępny.
- Błąd zapisu wyniku nie zamienia udanego odsłonięcia w porażkę; nieznany kształt odpowiedzi trafia do logu.
- Bez zmiany schematu bazy.

## 1.9.1

- Naprawione testy gazetek (zależały od dzisiejszej daty) — CI znów zielone.
- Para Biedronka↔Lidl: nieudana decyzja pokazuje komunikat zamiast cichego „OK”.
- Geokodowanie sklepów Biedronki: zła odpowiedź dla jednego sklepu pomija tylko ten sklep; po 3 złych z rzędu
  przebieg się kończy (ponowienie następnego dnia).
- Status: ostrzeżenie Shakeomatu znika po późniejszym sukcesie tego samego konta (sukces innego konta go nie zdejmuje).
- Wiek migawki oszczędności z zapisanego znacznika, nie z dziennika zdarzeń (dziennik trzyma 30 dni).
- Schemat bazy v15: punkty sklepów mają klucz (sieć, kod), więc ten sam kod w Lidlu i Biedronce się nie zderza;
  migracja robi kopię `history.db.pre-geo-chain`.

## 1.9.0

- Wspólna wyszukiwarka: pole w pasku na każdej stronie i widok `/szukaj`. Szuka w paragonach, ofertach i promocjach,
  kuponach Lidla oraz (na żądanie) w katalogu Biedronki; wyniki mają znaczniki sieci i rodzaju.
- Przy produktach Biedronki ze znanym EAN: „Stan w sklepie” (cena i stan półki w wybranym sklepie, bez zapisu)
  oraz gwiazdka obserwowania (też dla starych kodów `n:<EAN>` Lidla).
- Katalog Biedronki pobierany tylko z przycisku „Szukaj też w katalogu Biedronki” (cache 10 min); błąd sesji
  pokazuje komunikat o ponownym logowaniu, a awarie trafiają do logu.
- Bez zmiany schematu bazy.

## 1.8.0

- Dostępność produktu na półce: obok ceny add-on odczytuje stan półki (jest / mało / brak) w wybranym sklepie.
  Sieci → Porównanie pokazuje znacznik stanu; „jest” także bez ceny.
- Push „obserwowane”: dopisek „brak na półce” przy promocji produktu, którego nie ma, oraz osobna wiadomość
  „wróciło na półkę” (tylko dla obserwowanych). Kolejka „wróciło” jest trwała i czeka na udaną wysyłkę.
- Odczyt półki (ręczny i poranny) ma wspólny zamek (`?m=shelf_busy`); ręczny odczyt zgłasza też błąd odczytu stanu.
- Koniec promocji z cennika zapisywany jako data (`promo_to`); brak sklepu albo konta loguje zdarzenie „shelf”.
- Baza w schemacie v14 (kolumna `shelf_prices.stock`); przed migracją powstaje kopia `history.db.pre-stock`.
- Odczyt to teraz dwa zapytania na produkt (cena + stan), do 120 dziennie przy 1 s przerwie.
- Mapowanie poziomu zapasu (0 = brak, 1–2 = mało, 3 = jest) do potwierdzenia w aplikacji Moja Biedronka.

## 1.7.0

- Ceny półkowe Biedronki: raz dziennie rano add-on odczytuje, ile obserwowane produkty (gwiazdka) i zatwierdzone pary
  kosztują dziś w wybranym sklepie. Push „obserwowane” dopisuje linię „… (było X, do Y) · Biedronka”, gdy cena jest
  niższa niż Omnibus.
- Nowa zakładka Ustawienia → „Ceny półkowe”: wybór sklepu z paragonów, status odczytu i „Sprawdź teraz”.
- Sieci → Porównanie: kolumna „Dziś na półce” (cena, znacznik promocji, data odczytu). Tabela przewija się poziomo
  na wąskim ekranie.
- Baza w schemacie v13 (tabele `shelf_prices`, `settings`); przed migracją powstaje kopia `history.db.pre-shelf`.
- W 1.6.2 (bez osobnego wydania): Shakeomat — przycisk z godziną, wynik na karcie, 409 nie jest błędem.

## 1.6.1

- Poprawka 1.6.0: logo w nagłówku panelu (`static/mark.svg`) nie trafiało do obrazu add-onu (pominięte w `package-data`),
  więc przeglądarka dostawała 404. Test pilnuje teraz, by każdy plik z `static/` wchodził do pakietu.

## 1.6.0

- **Nazwa i logo:** panel w pasku bocznym nazywa się „Zakupy”, nagłówek „Zakupy (Lidl + Biedronka)”. Nowe logo: kwadrat
  dzielony po przekątnej (Lidl i Biedronka), koszyk na linii podziału — w sklepie add-onów i w nagłówku panelu.
- **Menu w 5 działach** zamiast 12 zakładek: Paragony (Paragony, Produkty), Kupony, Oszczędności (Oszczędności,
  Oszczędzanie), Analiza (Ceny, Miesiące, Rytm, Kraje, Sieci), Ustawienia (Konta, Status — kropka alertu na dziale).
  Adresy stron bez zmian, więc linki z Budżetu działają jak dotąd. Znak Biedronki w logo to na razie mały PNG ze sklepu
  Budżetu (rozmyty przy dużych rozmiarach) — do wymiany na oficjalny wektor.

## 1.5.2

- **Biedronka: oszczędności miesiąca miały znak minus** (np. −495 zł zamiast +495 zł): rabat pozycji z paragonu Biedronki był
  zapisywany jako dodatni, a reszta kodu (oszczędności, cena po rabacie) zakłada ujemny jak w Lidlu. Poprawiony parser i migracja
  bazy do wersji 12, która odwraca znak rabatu istniejących pozycji Biedronki (kopia `history.db.pre-bdr-discount`).

## 1.5.1

- **Mapa sklepów Biedronki:** adresy sklepów z paragonów są geokodowane w Nominatim (OpenStreetMap; wychodzi tylko
  ulica, kod pocztowy i miasto, ≤1 zapytanie/s) i pojawiają się na mapie Rytmu jako punkty w osobnym kolorze.
  Brak trafienia = sklep bez punktu; błąd sieci albo zła odpowiedź → ponowienie następnego dnia.
- **Shakeomat:** błąd odsłonięcia to ostrzeżenie w Statusie (bez powiadomienia push), znika po 12 h.
- **Sieci:** „Przywróć” odrzuconą parę EAN, filtr kategorii `?kat=` zachowany po decyzji, wiek migawki Oszczędzania
  („Dane z …”, „nieaktualne” po 36 h).
- Migracja bazy do wersji 11: kasuje puste punkty sklepów Biedronki zapisane przez 1.5.0, które blokowały geokodowanie.

## 1.5.0

- **Zakładka „Oszczędzanie” (przy koncie Biedronki):** vouchery z datą końca, oferty „Tylko dla Ciebie” (cena, cena zwykła, rabat %,
  limit) i informacja o dostępnym Shakeomacie. Dane z ostatniego importu; błąd jednej części (vouchery albo oferty) nie kasuje drugiej.
  Odpowiedź API w nieznanym kształcie liczy się jako błąd widoczny w Statusie, a nie jako „brak ofert”.
- **Poranne powiadomienie:** linia „Biedronka: … (za N dni) · N oferty Tylko dla Ciebie”, gdy voucher wygasa w ciągu 3 dni.
- **Shakeomat:** przycisk „Odsłoń teraz” w zakładce oraz opcja `biedronka_auto_shakeomat` (domyślnie wyłączona), która rano
  odsłania Shakeomat i wysyła wynik na `notify.family`. To zapis na koncie przez nieoficjalne API Biedronki.
- Migracja bazy do wersji 10 (tabela `chain_savings`), kopia `history.db.pre-chain-savings`.

## 1.4.0

- **Zakładka „Sieci” (przy paragonach obu sieci):** porównanie cen Lidl ↔ Biedronka. Pary produktów powstają z tego samego EAN
  (automatycznie), z propozycji AI (wymaga klucza modelu) albo ręcznie przez wyszukiwarkę; każdą parę zatwierdzasz lub odrzucasz.
- **Porównanie i oszczędność:** dla zatwierdzonych par mediana cen z ostatnich 90 dni (zapasowo 12 miesięcy), różnica w %, tańsza sieć
  oraz kwota „tyle taniej wyszłoby w ciągu 12 miesięcy”, z filtrem kategorii i pokryciem (ile produktów i wydatków objęto parami).
  Ceny liczone za kg/l (gramatura w nazwie) albo za sztukę; para ważone↔sztuki albo o różnych gramaturach trafia do „Bez ceny”.
- Migracja bazy do wersji 9 (tabela `chain_pairs`), kopia `history.db.pre-chain-pairs`.

## 1.3.0

- **Biedronka obok Lidla:** add-on nazywa się teraz „Zakupy (Lidl + Biedronka)”. W zakładce Konta wybierasz sieć konta
  (Lidl Plus albo Moja Biedronka); logowanie do Biedronki robisz raz w przeglądarce (captcha i SMS), a w add-onie zostaje
  tylko token sesji. Import zaciąga pełną historię (świeże i starsze zakupy z pozycjami i EAN), potem przyrostowo.
- **Filtr sieci `?siec=`** w Paragonach (ze znacznikiem sieci przy paragonie), Cenach, Miesiącach, Rytmie i Oszczędnościach;
  pigułki „Wszystkie / Lidl / Biedronka” pojawiają się, gdy w bazie są paragony obu sieci. Podsumowanie miesiąca (push 1. dnia)
  dodaje linię „Lidl X zł · Biedronka Y zł”, a jego tytuł jest neutralny.
- Plik dla Budżetu (`receipts.json`) ma pole `chain` w każdym paragonie; prompt kategorii nie zakłada Lidla.
- Migracja bazy do wersji 8 (kolumna `tickets.chain`), kopia `history.db.pre-biedronka`.

## 1.2.1

- **Paragony z zagranicy (CZ, IT) pokazują pozycje:** szczegół paragonu i lista Paragonów czytały tylko polską
  tabelę pozycji, więc zagraniczny paragon miał „0 pozycji”, mimo że pozycje były zapisane. Teraz szczegół
  wylicza je w walucie paragonu (kwoty, rabaty, „Suma pozycji”, „Zapłacono”), lista pokazuje ich liczbę, a „taniej o”
  jest przeliczone na zł. Pozycje zagraniczne nie mają strony produktu, więc nie są linkami. Bez migracji bazy.

## 1.2.0

- **Zakładka „Kraje”:** porównanie cen produktów kupionych za granicą z cenami w Polsce. Model językowy sam
  proponuje po imporcie pary „produkt z paragonu CZ/IT ↔ konkretny produkt PL” (do trzech kandydatów), a Ty
  zatwierdzasz je albo odrzucasz („Bez odpowiednika”, z cofnięciem); parę można też dobrać wyszukiwarką katalogu PL.
- Koszyk porównawczy w PLN: ilość z paragonu zagranicznego × cena jednostkowa, wobec tej samej ilości po średniej
  cenie PL z 12 miesięcy przed zakupem (kurs NBP z dnia zakupu), z pokryciem „X z Y pozycji”. Porównanie liczy
  za kg/l przy wspólnej gramaturze, inaczej za sztukę; zł/kg i zł/szt bez wspólnej gramatury trafiają do „Bez ceny PL”.
- Przycisk „Sprawdź teraz” na zakładce (pobiera paragony z krajów z `extra_countries`); głęboki link `/kraje`
  z Budżetu.
- Migracja bazy do wersji 7 (tabela `country_pairs`), kopia `*.pre-countries-pairs`. Powiadomienie miesięczne ma
  linię „W tym za granicą”; pozycje zagraniczne nie wypierają polskich z limitu klasyfikacji.
- Szybsza zakładka Kraje: katalog produktów PL jest liczony raz na dzień i po zmianie danych.

## 1.1.0

- **Paragony z innych krajów (CZ, IT):** nowa opcja `extra_countries` (domyślnie pusta = bez zmian). Pobieramy
  paragony z zakupów za granicą na tym samym logowaniu, raz dziennie i przy „Sprawdź teraz”; pełna historia,
  bez duplikatów. Kwoty w Paragonach, Miesiącach i w Budżecie liczone w PLN po średnim kursie NBP (ostatni dzień
  roboczy przed zakupem), oryginał w nawiasie i flaga kraju; filtr kraju na liście paragonów.
- Pozycje zagraniczne (parser cs/it) trafiają do osobnej tabeli; Produkty, Ceny, Oszczędności, kupony i Rytm
  pozostają polskie. Kategorie dla Budżetu nadaje model językowy także pozycjom zagranicznym.
- Eksport do Budżetu ma pola kraju, waluty, kwoty oryginalnej i kursu.
- Migracja bazy do wersji 6 z kopią `*.pre-countries`.
- Znane ograniczenie: kurs NBP pobierany osobno dla każdego dnia zakupu (pełny import dużej historii zagranicznej
  trwa dłużej).

## 1.0.0

- **Wersja 1.0.0** — uznana za stabilną; bez zmian w działaniu.

## 0.23.1

- **Oszczędności — rodzaje promocji:** na żywo „Inne” obejmowało 67% promocji, głównie wewnętrzne kody ze starego
  formatu paragonu. Teraz kody trafiają do jednej pozycji „Kody promocji (stary format paragonu)”, a „N% taniej”,
  „RABAT N%” do „Rabat procentowy”; nowa grupa „Gratis” (np. „1+1 gratis”).

## 0.23.0

- **Zakładka „Oszczędności” (E27):** ile dały kupony Lidl Plus i promocje na pozycjach paragonów — suma, udział
  w zakupach, trend miesięczny w stosie (kupony / promocje), ranking produktów z kuponami (ile razy użyty, średnio,
  ostatnio, tytuł kuponu) i rodzaje promocji w grupach z rozwinięciem. Filtry konta i okresu jak w Rytmie.
  Kupony ogólne (różnica nagłówka paragonu i pozycji) są pokazane osobno, poza sumami. Bez powiadomień i bez
  zmian w aktywacji kuponów.

## 0.22.1

- **Produkt na wagę i na sztuki:** przy produkcie sprzedawanym w obu formach podsumowanie pokazuje osobno średnią
  cenę za kg i za szt. (z liczbą zakupów każdej formy); wykres w tej jednostce, w której wydano więcej.
- **Gramatura:** rozpoznaje mnożnik po rozmiarze („100 g x2”, „1,5l*6”), nie myli go z „x 40%” ani z ułamkiem.
- **„Mniej w opakowaniu”:** zmiana liczy się, gdy przed i po były co najmniej 2 dni zakupu (mniej fałszywych
  alarmów); w wierszu jest cena półkowa przed i po.
- **Kaucje w czasie:** legenda i zielony słupek dla zwrotów zamiast półprzezroczystego.
- Naprawione sprawdzanie stylu kodu w CI (bez zmian w działaniu).

## 0.22.0

- **Gramatura z nazwy produktu (E25):** add-on odczytuje gramaturę (g, kg, ml, l, szt., także „2x500 g”) z nazwy
  paragonowej — tylko regułami, bez AI.
- **„Mniej w opakowaniu” (shrinkflation):** w zakładce Ceny nowa sekcja z produktami, których opakowanie zmalało
  (0,5–1× poprzedniej gramatury) przy cenie półkowej nie niższej niż przedtem, z ostatnich 365 dni: stara → nowa
  gramatura, cena za kg/l przed i po, data przejścia. „Ten sam produkt” to ten sam kod, powiązanie z E21 albo
  identyczna nazwa bez gramatury. Bez powiadomień.
- **Cena za kg/l na wykresie produktu:** karta pod wykresem ceny, gdy każdy zakup ma gramaturę w kg lub l.
- **Produkty:** ilości sztuk i kilogramy liczone osobno, przy filtrze produktu liczba zakupów i średnia cena
  za kg albo sztukę, nowy wykres kaucji w czasie (pobrane / zwrócone).
- Zerowa gramatura w nazwie (np. „0 l”) nie jest już traktowana jako gramatura.

## 0.21.2

- Nagrody: próg Kupon Plus liczy się jako zdobyty, gdy wydana kwota go osiąga — Lidl nie zawsze oznacza go statusem „Won”, przez co panel pokazywał ujemne „Brakuje …” do progu, który był już za nami.

## 0.21.1

- Zapytania do routera LLM niosą nagłówek `User-Agent: ha-lidl/<wersja>`, dzięki czemu panel LLM (:3004) pokazuje, który add-on używa którego modelu. Bez zmian w działaniu.

## 0.21.0

- **Paragony co godzinę (E24):** od 7:00 do 23:00 w dni, gdy sklepy są otwarte (pn–sob i niedziele handlowe,
  wyliczane z ustawy), add-on pobiera nowe paragony; poranny przebieg o 7:00 działa jak dotąd. To tylko
  paragony — bez kuponów i powiadomień. Plik dla Budżetu i kategorie odświeżają się tylko wtedy, gdy przyszedł
  nowy paragon, a pusty przebieg nie zostawia wpisu w osi czasu Statusu.
- **Gazetki — naprawa po serii błędów modeli Google:**
  - Paczka, której nie udało się przetworzyć w 30 próbach, nie przepada: wraca następnego dnia o 6:00, dopóki
    gazetka trwa (w Statusie „odłożona”, nie „porzucona”). Paczki zakończonej gazetki nie są już próbowane.
  - Po 3 nieudanych rundach — albo od razu, gdy modele Google wyczerpały limity — do kolejki dochodzą **modele
    awaryjne** (nowa opcja `llm_fallback_models`, domyślnie `ministral-14b-2512`). Ich oferty muszą mieć rabat
    i wspólne słowo z nazwą Twojego produktu — bez tego pomiar pokazał 14–50 fałszywych dopasowań na 10 prawdziwych.
  - Odłożona paczka to w Statusie „Uwaga”, nie alert (wraca sama); paczki zakończonej gazetki nie pokazują się
    już jako „w toku”.
- Godzinny import nie zapisuje świeżego paragonu bez szczegółów (zostaje w kolejce do następnego przebiegu)
  i nie dopisuje wpisu o wygasłej sesji co godzinę — sesję zgłasza poranny przebieg.

## 0.20.0

- **Zakładka „Status” (E23):** jedno miejsce zamiast logu add-onu. Na górze werdykt — „Wszystko działa” albo
  „N spraw wymaga działania” z linkiem do naprawy — i stan obszarów: konta i system, zapytania AI, gazetka
  (pasek postępu paczek), przebiegi zaplanowane (07:00, 18:00, 1. dnia) i import paragonów. Szczegóły
  w zakładkach (kroki porannego przebiegu, zapytania AI według modelu, sesje kont, wersja, baza, plik dla
  Budżetu), na dole oś czasu z 30 dni z filtrem obszaru. Gdy coś trwa, strona odświeża się sama.
- **Dziennik zdarzeń:** add-on zapisuje w bazie przebiegi, import, kupony kont, gazetkę, każde zapytanie AI
  (wynik i czas), plik dla Budżetu i start add-onu; starsze niż 30 dni znikają.
- **Alerty:** czerwona kropka przy zakładce Status, gdy coś wymaga działania (wygasła sesja konta, nieudany
  albo pominięty poranny przebieg, odrzucony klucz AI, porzucona paczka gazetki). Nowa opcja
  **`alert_notify`** — usługa notify (np. telefon), która dostaje jeden push na problem; puste = tylko kropka.
- Odrzucony klucz AI wstrzymuje gazetkę na 6 h zamiast zużywać próby paczek.

## 0.19.1

- **Link do paragonu z Budżetu Domowego:** adres `/app/<add-on>/paragony/<id>` otwiera od razu ten paragon
  (Home Assistant przekazuje do panelu tylko jego stronę startową, więc panel sam przechodzi do paragonu).

## 0.19.0

- **Kategorie produktów dla Budżetu Domowego (E6):** każdy produkt ma kategorię — spożywcze, drogeria,
  dla dzieci, inne. Na stronie produktu karta „Kategoria w Budżecie” (jedno dotknięcie zmienia ją ręcznie;
  ręczna wygrywa zawsze). Nowe produkty klasyfikuje model językowy po imporcie (jeśli skonfigurowany),
  bez odpowiedzi zostają „do sprawdzenia” — lista w zakładce Produkty.
- **Podział paragonu:** na paragonie sekcja „Podział dla Budżetu” — kwota zapłacona rozbita na kategorie
  (po rabatach i kuponach; kaucja za butelki w spożywczych).
- **Plik dla Budżetu:** po każdym imporcie add-on zapisuje `/share/lidl/receipts.json` (paragony z podziałem
  na kategorie); Budżet Domowy dopasuje je do płatności kartą. Add-on dostaje dostęp do `/share`.

## 0.18.1

- **Kupony ogólne bez auto-aktywacji:** rabaty od kwoty zakupów (np. 10 zł przy zakupach za 100 zł) nie są
  już aktywowane automatycznie — aktywujesz je sam w panelu albo w aplikacji, gdy planujesz większe zakupy.
- **Znacznik „online”:** kupony tylko do sklepu internetowego (wg kanału podanego przez Lidl Plus) mają
  w panelu znacznik i nie są aktywowane automatycznie.

## 0.18.0

- **Kupony na start (E22):** panel otwiera się na zakładce Kupony (pierwsza w menu); Konta są osobną
  zakładką. Baner podsumowania miesiąca przeniesiony na Kupony. Przycisk „Sprawdź teraz” usunięty —
  kupony sprawdzają się same codziennie.
- **Szybsze zakładki:** wyniki liczone z historii (ranking, lista kuponowa, ceny, efekt kuponów) są
  trzymane w pamięci do następnej zmiany paragonów i liczone z góry po starcie i po porannym imporcie.
  Gwiazdka i przełącznik auto-aktywacji odświeżają tylko swój wiersz zamiast całej strony.
- **Gazetka:** strony bez ofert spożywczych (informacje, porównania cen z konkurencją, odzież, narzędzia,
  dom, rośliny, znicze) nie trafiają do modelu — ok. 25% mniej zapytań na gazetkę. Drogeria zostaje.

## 0.17.0

- **Rytm (E9/E10):** nowa zakładka. Heatmapa dzień tygodnia × godzina pokazuje, kiedy kupujemy
  (wizyty albo wydatki, z najczęstszą porą wyróżnioną), z informacją, ile paragonów ma godzinę zakupu.
  Mapa sklepów: wielkość punktu to liczba wizyt, dymek prowadzi do paragonów sklepu. Lista sklepów:
  wizyty, wydatki, średni paragon, oszczędności, ostatnia wizyta i podział między konta; kliknięcie
  otwiera Paragony z filtrem sklepu. Filtry konta i okresu (12 miesięcy albo cała historia) działają na żywo.
- Współrzędne sklepów pochodzą z publicznej listy sklepów Lidl Plus (bez logowania), pobieranej tylko
  przy nowym sklepie; kafelki mapy ładuje przeglądarka z OpenStreetMap.

## 0.16.0

- **Miesiące (E19):** nowa zakładka z podsumowaniem miesiąca w stylu „Wrapped”: ile zostawiliśmy w Lidlu
  (z porównaniem do poprzedniego miesiąca i tego samego miesiąca rok wcześniej), wizyty, średni paragon,
  oszczędności i kaucje; na co wydaliśmy najwięcej i czego kupiliśmy najwięcej sztuk, najlepsza okazja,
  produkty kupione pierwszy raz; największy paragon, ulubiony dzień, godzina i sklep, podział między konta;
  miejsce miesiąca w historii. Strzałki i lista prowadzą do każdego miesiąca od pierwszego paragonu;
  bieżący miesiąc bez porównań do jego końca.
- 1. dnia miesiąca o 10:00 powiadomienie z podsumowaniem poprzedniego miesiąca (oba telefony); przez
  pierwszy tydzień miesiąca strona Konta prowadzi do podsumowania (HA otwiera z powiadomienia stronę główną).
- Sześć zakładek na telefonie układa się w dwóch rzędach po trzy.

## 0.15.0

- **Paragony (E8):** nowa zakładka. „Szukaj produktu” przeszukuje całą historię, także stare nazwy ze
  starszych paragonów, i prowadzi do listy wszystkich zakupów produktu (data, godzina, sklep, konto, ilość,
  cena, rabaty, zapłacono) z podsumowaniem. Z każdego zakupu przejście do paragonu: pozycje z rabatami
  (kupon / promocja), kaucje, użyte kupony i rozliczenie do kwoty zapłaconej; szukany produkt jest wyróżniony.
  Lista wszystkich paragonów po miesiącach (liczba i suma miesiąca), filtry konto / sklep / daty na żywo,
  paragony bez pozycji i nierozpoznane oznaczone.
- Nazwa produktu w rankingu Produktów i przycisk na stronie ceny produktu prowadzą do jego zakupów.
- Pięć zakładek mieści się w jednym rzędzie na telefonie.

## 0.14.3

- **Ceny (E7):** „Najbardziej podrożały/potaniały” pokazują tylko produkty, na które wydajemy co najmniej
  50 zł rocznie — sezonowe owoce i warzywa kupowane za kilka złotych nie zasłaniają już ważnych zmian.
  Pełna lista porównanych produktów i inflacja koszyka bez zmian.

## 0.14.2

- **Łączenie nazw (E21):** połączenia starych kodów produktów z nowymi (import jednorazowy,
  `POST produkty/laczenie/import`) mają pierwszeństwo przed dopasowaniem po nazwie — Produkty, Ceny i lista
  kuponowa liczą wtedy wspólną historię. Pusta lista cofa wszystkie połączenia; pozycje paragonów się nie zmieniają.

## 0.14.1

- **Eksport do łączenia nazw (E21):** lista nowych kodów obejmuje teraz wszystkie produkty z nowych paragonów
  (z oznaczeniem, czy mają już połączenie ze starymi), nie tylko te bez historii.

## 0.14.0

- **Eksport do łączenia nazw (E21):** `produkty/laczenie/kandydaci.json` w panelu (tylko odczyt) — produkty ze
  starych paragonów, które nie łączą się z nowymi kodami, i nowe kody bez starszej historii, z cenami i datami
  zakupów. Służy do jednorazowego dopasowania par przed etapem łączenia.

## 0.13.3

- **Ceny — porównanie z 6 miesięcy:** mediana ceny z ostatnich 6 miesięcy wobec tych samych 6 miesięcy rok wcześniej
  (było: 3). Porównanie obejmuje więcej rzadziej kupowanych produktów, a sezonowe wahania warzyw i owoców mniej
  zniekształcają listy podwyżek i obniżek.

## 0.13.2

- **Ceny — „Co nie jest porównane”:** przy każdej grupie, ile wydatków jest pod kodami ze starych paragonów
  (sprzed zmiany formatu), oraz przykładowe nazwy: stare produkty niekupowane od 3 miesięcy i produkty
  z pierwszym zakupem w ostatnim roku. Pomaga ocenić, czy niskie pokrycie porównania wynika z niepołączonych kodów.

## 0.13.1

- **Ceny — „Co nie jest porównane”:** w karcie „Nasz koszyk” zwinięte rozbicie wydatków z 12 miesięcy: porównane,
  niekupowane w ostatnich 3 miesiącach, kupowane wcześniej ale nie w tych samych miesiącach rok temu, pierwszy
  zakup w ostatnim roku (nowy produkt albo zmieniony kod lub nazwa). Pomaga ocenić, ile koszyka obejmuje porównanie.
- Poprawna odmiana: „Porównanie dla 83 produktów”.

## 0.13.0

- **Nowa zakładka „Ceny”:** jak zmieniają się ceny tego, co kupujemy (cena z półki, rok do roku: mediana
  z ostatnich 3 miesięcy wobec tych samych miesięcy rok wcześniej).
  - **Nasz koszyk:** zmiana cen ważona tym, ile na produkt wydajemy, z wykresem miesięcznym od początku
    historii i informacją, jaką część wydatków obejmuje porównanie.
  - **Najbardziej podrożały / potaniały:** po 5 produktów.
  - **Wszystkie porównane produkty:** wyszukiwanie na żywo, kolejność wg zmiany ceny albo wydatków.
  - **Wykres ceny produktu:** cena na półce w czasie i cena zapłacona przy każdym zakupie (po kuponach
    i promocjach), najtańszy zakup i liczba zakupów z rabatem.

## 0.12.2

- **Promocje z lidl.pl znów działają:** lidl.pl odrzucał zapytanie add-onu (401) z powodu nagłówka `Accept`;
  sporadyczne sukcesy brały się z 5-minutowej pamięci podręcznej po stronie Lidla.
- **Spóźniona gazetka w porannym powiadomieniu:** linia „Nowe promocje” (dawniej „Promocje od dziś”) pokazuje
  trwające promocje, których jeszcze nie zgłoszono — każdą raz. Trafienia z gazetki przetworzonej po 07:00 dnia
  startu przychodzą następnego ranka, póki promocja trwa. Obserwowane produkty dostają te same promocje
  („od 8 paź”, gdy zaczęła się wcześniej).

## 0.12.1

- **Efekt kuponów bez mylącego porównania:** do 6 listopada okno „ostatnie 30 dni” obejmuje jeszcze dni sprzed
  add-onu, więc paski i „X% mniej niż zwykle” są ukryte; zamiast nich informacja, od kiedy porównanie będzie
  miarodajne. Kwota z kuponów, promocje i lista aktywowanych kuponów zostają.

## 0.12.0

- **Gwiazdka także dla produktów spoza listy:** pole Szukaj w „Kupowane regularnie” pokazuje pod wynikami „Inne
  kupowane produkty” — kupione rzadziej, niż wymaga lista (np. raz). Gwiazdka przenosi produkt na górę listy z dopiskiem
  „spoza listy”; kupony na niego są aktywowane, a kupony i promocje trafiają do powiadomienia o obserwowanych.
  Produkty znane tylko ze starych paragonów (bez numeru artykułu) nie mają gwiazdki.

## 0.11.0

- **Obserwowane produkty:** gwiazdka przy produkcie na liście „Kupowane regularnie” (zakładka Kupony). Obserwowane
  są na górze listy, a licznik „Obserwowane” pokazuje ich liczbę. Gwiazdka włącza też auto-aktywację kuponów
  produktu; wyłączenie auto-aktywacji zdejmuje gwiazdkę.
- **Osobne powiadomienie** (obok porannego, które się nie zmienia): po porannym sprawdzeniu i po „Sprawdź teraz”,
  gdy na obserwowany produkt jest ważny kupon (z kontem) albo promocja startująca dziś. O każdym kuponie i każdej
  promocji tylko raz.

## 0.10.1

- **Nowy układ zakładki Kupony:** kupony w tym tygodniu (z zakładkami kont), Nagrody, Efekt kuponów, a na końcu
  Kupowane regularnie z wyszukiwarką.
- **Szukaj dotyczy tylko „Kupowanych regularnie”** i stoi przy tej liście. Kupony kont na zakładkach są zawsze
  pełne i nie otwierają się same po wpisaniu frazy.

## 0.10.0

- **Efekt kuponów:** nowa sekcja na górze zakładki Kupony — kwota rabatów kuponowych z ostatnich 30 dni
  i porównanie ze średnią 30-dniową z 12 miesięcy przed 7.10.2026 (start add-onu), z promocjami osobno.
  Pod spodem zwinięta lista aktywowanych kuponów z wynikiem: wykorzystany (rabat na paragonie tego konta),
  przepadł, w toku albo brak danych (kupony ogólne i sprzed 0.9.2 nie mają kodów artykułów, więc ich nie
  rozstrzygamy). Do ok. 6.11.2026 okno 30 dni nachodzi jeszcze na okres sprzed add-onu.

## 0.9.2

- **Archiwum kuponów:** kupon, który znika z listy Lidla, zostaje w bazie (z kodami artykułów i datą zniknięcia)
  zamiast być kasowany. Panel i auto-aktywacja widzą tylko bieżące kupony — bez zmian; archiwum posłuży do
  policzenia, które kupony wykorzystaliśmy, a które przepadły.

## 0.9.1

- **Gazetka:** gdy model jest przeciążony po stronie dostawcy, add-on od razu próbuje następnego z listy
  zamiast czekać 10 minut na ten sam.

## 0.9.0

- **Promocje z gazetki:** add-on czyta cotygodniową gazetkę przez model językowy z obsługą obrazów (opcje
  **Adres i klucz API modelu językowego**, **Modele wizyjne**; puste = wyłączone). Strony idą w paczkach po 5,
  w tle; przy limicie modelu add-on przechodzi do następnego z listy. Promocje na produkty z zakładki Kupony
  trafiają do linii „Promocje od dziś” w porannym powiadomieniu (bez kuponów Lidl Plus — te aktywuje add-on).
- Każdy produkt w linii „Promocje od dziś” występuje raz, nawet gdy ofertę ma kilka źródeł.
- Promocje odświeżają się też przy starcie add-onu, więc „Sprawdź teraz” po aktualizacji nie czeka do rana.

## 0.8.0

- **Promocje od dziś w porannym powiadomieniu:** gdy w sklepie startuje promocja na produkt z listy „Kupowane
  regularnie” (ten sam przełącznik co przy kuponach), powiadomienie o 07:00 dostaje linię z rabatem i datą końca,
  np. „Produkt A −20% przy 2 szt. (do 10 paź)”. Źródła: promocje z lidl.pl (bez cen kuponowych Lidl Plus — te
  aktywuje add-on) i oferty sklepu, w którym robicie najwięcej zakupów. Bez logowania, bez nowych opcji.

## 0.7.2

- **Rabaty od kwoty zakupów w różnych sekcjach:** kupon „min. 200 zł” Lidl pokazuje wśród zwykłych kuponów, nie
  w rabatach od zakupów, a i tak pozwala na jeden taki rabat naraz. Add-on traktuje wszystkie kupony ogólne (bez
  konkretnych produktów) jako jedną grupę — koniec codziennych nieudanych prób.

## 0.7.1

- **Kupony ogólne (rabat od zakupów):** add-on traktuje je jako jedną grupę — Lidl pozwala na jeden aktywny naraz,
  także przy różnych progach („min. 100 zł” i „min. 200 zł”). Koniec codziennych nieudanych prób i „Nie udało się”.
- **Kupon Plus:** kwoty progów leżących blisko siebie (np. 50/300/500 zł) już na siebie nie nachodzą — podpis ma
  zawsze najbliższy i ostatni próg; rabat nagrody bez gwiazdki.

## 0.7.0

- **Nagrody na górze zakładki Kupony:** niezdrapane **zdrapki** każdego konta z datą ważności (w ostatnim dniu na
  czerwono) i **Kupon Plus** jako pasek z progami jak w aplikacji — wydana kwota, ile brakuje do następnego progu,
  nagroda za niego i dni do końca akcji.
- **Zdrapki w powiadomieniach:** linia „Zdrapki” w porannym powiadomieniu (przychodzi także bez kuponów) i osobne
  przypomnienie o 18:00, gdy zdrapka wygasa tego dnia — nie zastępuje porannego.
- Nagrody odczytują się przy starcie add-onu i z „Sprawdź teraz”; add-on tylko czyta, niczego nie zdrapuje.

## 0.6.1

- **Kupony kont jako zakładki:** listy kuponów każdej osoby są zakładkami w jednym rzędzie (na starcie zwinięte),
  z podsumowaniem „aktywne N z M · tylko tu: K”; łatwo przejść od jednej karty do drugiej.
- Przy każdym kuponie znacznik **„wspólny”** (jest na obu kontach) albo **„tylko <osoba>”**.
- Na telefonie znacznik, status i „Aktywuj” są pod nazwą kuponu (nic nie nachodzi na tekst).

## 0.6.0

- **Którą kartę wziąć:** poranne powiadomienie poleca kartę z lepszymi kuponami na Wasze produkty (aktywne kupony
  na produkty z listy „Kupowane regularnie”, ważone tym, jak często je kupujecie) — kupony różnią się między kontami,
  a przy kasie skanuje się jedną kartę.
- **Czytelniejsze powiadomienie:** kupony każdej karty w skrócie, wspólne w linii „Obie:”, osobno „Koniec dziś”;
  dotknięcie otwiera panel, nowe powiadomienie zastępuje poprzednie. Przychodzi codziennie rano, gdy jest co polecić.
- **Kupony „Twój sklep” do wyboru** (np. 10/20/30 zł na zakupy od 100 zł, można aktywować jeden): add-on bierze
  najniższą kwotę i nie próbuje pozostałych.
- Poprawka: wyszukiwanie na Produktach znajduje każdy produkt z zakresu dat (wcześniej tylko z pierwszych 200).

## 0.5.0

- **Automatyczna aktywacja kuponów (na start w trybie próbnym).** Codziennie o 7:00 add-on pobiera kupony każdego
  konta (wszystkie sklepy i „Twój sklep”) i aktywuje kupony ogólne oraz kupony na produkty z listy „Kupowane
  regularnie”. Dopóki nowa opcja **Automatyczna aktywacja kuponów** jest wyłączona, tylko pokazuje, co by aktywował.
- **Powiadomienie** na `notify.family`: jedno na przebieg, z nowymi kuponami obu kont i datami ważności. Add-on
  dostał do tego uprawnienie do API Home Assistanta.
- **Zakładka Kupony:** kupony tego tygodnia na każdym koncie ze statusem, przycisk **Aktywuj** przy pozostałych
  i **Sprawdź teraz**.
- **Opcja Godzina dziennego przebiegu** (domyślnie 07:00): o tej porze pobierają się też nowe paragony (wcześniej
  co 24 h od startu add-onu).
- **Wyszukiwanie i zmiany na żywo:** pole Szukaj na Produktach i Kuponach filtruje w trakcie pisania; daty, krok,
  przełączniki i aktywacja działają bez przeładowania strony. Lista rozwijana produktów przy wykresie zastąpiona
  wyszukiwaniem.
- **Najczęściej kupowane** liczone z zakresu dat wykresu (wcześniej z całej historii, przez co „Wykres” produktu
  niekupowanego od roku był pusty); przy dacie „ostatnio” rok, gdy to nie bieżący rok.

## 0.4.0

- Nowa zakładka **Kupony**: produkty kupione co najmniej 3 razy w ostatnich 12 miesiącach (na wszystkich kontach razem), z liczbą zakupów, datą ostatniego, użyciami kuponów i kwotami z kuponów i promocji.
- Przy każdym produkcie przełącznik **auto-aktywacji kuponów** — domyślnie włączony, odznaczenie zapisuje się od razu. Sama aktywacja kuponów przyjdzie w kolejnej wersji; ta lista będzie dla niej regułą.
- Produkty znane tylko ze starszych paragonów (bez numeru artykułu, który mają kupony) są oznaczone „bez kodu kuponu” — do nich kuponu nie da się dopasować.

## 0.3.3

- **Kaucje pobrane i zwrócone osobno.** Poprzednia wersja wyliczała jedno saldo kaucji i obcinała je do zera, więc zwroty (kaucja za zgrzewki, skrzynki, opakowania bez kaucji) znikały, a kaucje wychodziły zawyżone. Teraz karta oszczędności i podsumowanie pod wykresem pokazują „kaucje pobrane” i „kaucje zwrócone”, a „zapłacono łącznie” to pozycje po rabatach plus pobrane minus zwrócone.
- Przy pobieraniu paragonów zapisujemy też: godzinę zakupu (czas lokalny z paragonu), sklep (kod, nazwa, adres, miejscowość), sposób płatności, użyte kupony, opis rabatu przy pozycji i flagę ważenia. Na razie bez nowych ekranów, to baza pod kolejne etapy (sklepy, godziny zakupów, kupony, ceny w czasie).
- Zapisujemy oczyszczoną, skompresowaną kopię szczegółu każdego paragonu (bez danych karty, kasjera i danych fiskalnych, ok. 1,3 MB na ~500 paragonów). Dzięki niej kolejne zmiany sposobu czytania paragonów przetwarzamy lokalnie, bez ponownego pobierania z Lidla.
- Po aktualizacji paragony pobierają się od nowa (ok. 20 minut, w tle, panel pisze, z ilu paragonów liczone są kaucje); pozycje, wykres i oszczędności są widoczne przez cały czas.

## 0.3.2

- Ekran Produkty pokazuje **ile zapłacono łącznie** (suma kwot paragonów po rabatach, z kaucją) i **ile z tego to kaucje** — w karcie oszczędności za całą historię oraz pod wykresem dla wybranego zakresu dat.
- Kaucje wyliczamy z paragonów (kwota paragonu minus pozycje po rabatach), więc nie wymaga to ponownego pobierania historii. Przy filtrze na jeden produkt i w mierze „Sztuki” pod wykresem zostaje sama suma wydatków na produkt (kaucja i kwota paragonu nie są przypisane do produktu).

## 0.3.1

- **Starsze paragony są teraz czytane.** Paragony sprzed 27 marca 2026 przychodzą z API w innym formacie (lista pozycji zamiast HTML); wersja 0.3.0 pobierała je, ale nie rozpoznawała, więc ranking i wykres obejmowały tylko ostatnie pół roku. Teraz cała historia (od 2019) trafia do wykresu i rankingu.
- Ten sam produkt ze starszych i nowszych paragonów jest łączony po nazwie, gdy nazwa pasuje do dokładnie jednego produktu z nowszych paragonów (kody w obu formatach są różne).
- **Oszczędności liczone z rabatów na pozycjach paragonów**, osobno kupony Lidl Plus i promocje. Pole „zaoszczędzono” z listy paragonów Lidl wypełnia tylko od sierpnia 2026, więc dawało zaniżoną kwotę (210,70 zł). Przy niepełnym imporcie panel pisze, z ilu paragonów liczy.
- Paragony, z których nie udało się odczytać żadnych pozycji, są zliczane i pokazywane w panelu zamiast cichego pominięcia.
- Konto bez historii (np. dodane później druga osoba) ma w panelu Produkty własny przycisk **Pobierz historię**.
- Po aktualizacji historia zakupów pobiera się od nowa (ok. 15 minut, automatycznie w tle); tokeny kont nie są ruszane.

## 0.3.0

- Nowy ekran **Produkty** (zakładka obok Kont): oszczędności z dotychczasowych paragonów (łącznie i z ostatnich 12 miesięcy), ranking najczęściej kupowanych produktów (liczba zakupów, ostatnia cena, średni cykl) oraz wykres wydatków.
- Wykres wydatków w dowolnym zakresie dat, krok tydzień / miesiąc (domyślny) / kwartał / rok, opcjonalnie dla jednego produktu, w złotych lub sztukach.
- Import historii paragonów: przycisk **Pobierz historię** przy koncie (pierwszy raz, wszystkie lata, powoli i z wznawianiem), potem codziennie tylko nowe paragony. Produkt to kod artykułu z paragonu.
- Baza historii w `/data/history.db` (SQLite) wchodzi do kopii zapasowych add-onu — traktuj kopie jak dane poufne (to Wasze zakupy).

## 0.2.0

- Nowy wygląd panelu wzorowany na aplikacji Lidl Plus (styl „Lidl Plus styl”, `docs/DESIGN.md`): płaskie karty, pigułkowe przyciski, awatary kont, statusy z ikoną, ponumerowane kroki logowania.
- Font Figtree (OFL) zamiast Inter i Source Serif; ikony inline SVG.
- Układ zgodny z makietami na telefon i komputer; funkcje bez zmian.

## 0.1.0

- Panel Ingress: dodawanie, logowanie, sprawdzanie i usuwanie kont Lidl Plus.
- Logowanie ręczne przez przeglądarkę (OAuth PKCE), tokeny w `/data/accounts/` (0600), zapis atomowy.
- Blokada per konto przy odświeżaniu tokenu (Lidl rotuje refresh token).
