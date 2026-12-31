# E34.D: design Kauflanda

Zakres: `ROADMAP_E34_kaufland.md`, sekcja D. Kod add-onu bez zmian do akceptacji makiet. Cel ok. 40 min.

## Kroki
1. **Zrzuty aplikacji** (user wkleja je w czacie): paragon, lista paragonów, kupony, oferty. Kopie w
   `~/dev/kaufland-design-refs`, poza repo (prawa autorskie, dane osobowe).
2. Makiety skillem `impeccable` jako Artifact, 390 px i komputer: konto i logowanie, paragon, kupony, wspólna lista
   z filtrem trzech sieci. Bez logo i fontów Kauflanda (Figtree zostaje), dane na makietach zmyślone.
3. **Akceptacja usera.**
4. Sekcja „Kaufland” w `DESIGN.md` i zakres `.chain-kaufland` w `app.css` (wzór: sekcja „Biedronka”), ze wspólnym
   `.chain-tag--kaufland`; akcent sieci rozróżnialny od czerwieni Biedronki.

## Rollback
`git revert`; usunięcie `~/dev/kaufland-design-refs`.

## Wykonawca
Bez workera (makiety i jeden blok stylów).
