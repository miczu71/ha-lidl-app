# E34.0: spike Kaufland i bramka

Zakres i bramka: `ROADMAP_E34_kaufland.md`, sekcja K0. Add-on bez zmian; praca poza repo. Cel ok. 40 min.

## Kroki
1. **K0a REA APK** (bez konta, statycznie, nic z APK nie uruchamiam): APK w `~/dev/kaufland-apk/` (XAPK z APKPure),
   pakiet, wersja, SHA-256, certyfikat podpisu; teksty z dex i zasobów: kupony, oferty, sklepy, ceny, nagrody,
   scope'y OAuth. Dekompilacja wybranych klas tylko, gdy teksty nie wystarczą (wzorzec `PLAN_E28_0a_apk.md`).
2. **K0b konto** (logowanie robi user): `~/dev/kaufland-spike/spike.py` — `login` (link PKCE), `code` (wklejony adres
   `com.kaufland.kaufland://…`), `probe`/`report` (same GET-y; na ekran tylko liczby i nazwy pól). Tokeny 0600 w
   `data/`; żadna komenda nie czyta stdin, więc działa też przez `!`.
3. **Bramka:** GO = ≥1 paragon z pozycjami i działające odświeżanie tokenu. Wynik do ROADMAP.

## Rollback
`rm -r ~/dev/kaufland-apk ~/dev/kaufland-spike`, wylogowanie urządzeń w Kauflandzie; w repo `git revert` docs.

## Wykonawca
Bez workera (zmian w add-onie brak).

## Wynik K0a (2026-12-31, statycznie, bez konta)
- `com.kaufland.Kaufland` 6.23.1 (176521), XAPK z APKPure, SHA-256 `97a845c0…5344`; podpis v2/v3 zadeklarowany
  przez Kaufland Informationssysteme (cert SHA-256 `01356c91…30ee4f`, kryptograficznie NIEZWERYFIKOWANY),
  source stamp Google. Natywna Android, 20× dex, bez Fluttera/RN. Wystarczyły teksty z dex.
- Hosty (GET bez tokenu; 401 = ścieżka istnieje):
  - `p.crm-dynamics.schwarz`: `/api/v2/customers/{id}/transactions` 401, `/api/customers/{cidaasId}/gamification/{country}` 401,
    `/api/customers/{cidaasId}/coupons` 403 (do sprawdzenia z tokenem);
  - `app.kaufland.net`: `/data/api/v7/offers/{storeId}`, `/api/v4/stores`, `/data/api/v1/config` — 401.
- W tekstach APK, host nieustalony: `/api/v1/{country}/coupon/{userPromotionId}/activate` i `/deactivate`
  (może należeć do modułu ładowania aut, nie do kuponów sklepowych), `/kapp/api/v1/personalised/offers/{storeId}`,
  `/data/api/v7/bff/offers/{storeId}`, `/api/v2/leaflets/{storeId}`.
- Niewiadome na K3: który endpoint aktywuje kupon sklepowy (w razie potrzeby jadx na wybranych klasach).

## Stan K0b
Skrypt `~/dev/kaufland-spike/spike.py` napisany, **ani razu nieuruchomiony** (auto mode zablokował próbne
uruchomienie). Kroki usera: `login` → logowanie w przeglądarce → `code '<adres>'` → `probe`.

## Wynik K0b (2026-12-31, konto) — bramka GO
- Logowanie na stronie Kauflanda + wklejenie adresu działa; odświeżenie tokenu działa.
- Paragony: są, pozycje mają `gtin`; kwoty w groszach (`int`), `quantity` float; pola m.in.
  `store{id,name,street,city}`, `promotions`, `positions[].materialGroup/itemno`, `refundPositions`, `receiptText`.
- Refresh token **rotuje** (add-on musi zapisywać nowy po każdym odświeżeniu); access ważny 86400 s.
- Z tym samym tokenem i nagłówkami: `coupons` 403 (1484 B, tyle co bez tokenu), `gamification` 404,
  `personalised/offers` 404; `app.kaufland.net` (`config`, `stores`, `offers`, `bff/offers`) 401.
  Wniosek (NIEZWERYFIKOWANY): inne nagłówki lub uwierzytelnienie niż dla paragonów. Przed K3/K4 jadx na klasach
  klienta HTTP. Do tego czasu K3 i K4 nie mają potwierdzonego źródła; publiczna oferta tygodnia z www działa.
