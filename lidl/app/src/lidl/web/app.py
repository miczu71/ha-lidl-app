"""Panel add-onu (Ingress): konta Lidl Plus i ich logowanie.

- Ingress: prefiks z `X-Ingress-Path` trafia do szablonów jako `base`; żądania spoza proxy
  Supervisora (172.30.32.2) są odrzucane (poza trybem dev).
- WebView aplikacji HA agresywnie cache'uje: HTML i odpowiedzi `no-store`, statyki z `?v=<wersja>`
  i `immutable`, wersja widoczna w stopce.
- Tokeny i wklejany adres callback nigdy nie trafiają do logów.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import aiohttp
from fastapi import FastAPI, Form, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from lidl import (
    __version__,
    alerts,
    catalog,
    chain_pairs,
    chain_savings,
    frisco_feed,
    ha_mqtt,
    pairs,
    shelf_prices,
)
from lidl.accounts import AccountStore, slugify
from lidl.budget_feed import BudgetFeed
from lidl.client.exceptions import LidlPlusAuthError, LidlPlusCannotConnect, LidlPlusError
from lidl.coupons import CouponRunner
from lidl.daily import EVENING, EVENTS_KEEP, MONTHLY, DailyJob, at_time_loop, hourly_loop
from lidl.geo import refresh_all_store_geo
from lidl.history import CANDIDATE_MIN_PURCHASES, CATEGORIES, History, ReceiptFilter
from lidl.leaflet import LeafletRunner
from lidl.promotions import PromotionRunner
from lidl.receipt import parse_detail
from lidl.rewards import RewardsRunner
from lidl.search import BiedronkaSearchCache, search_all
from lidl.service import LidlService
from lidl.settings import COUNTRY, Settings
from lidl.sync import HistorySync
from lidl.text import (
    CHAIN_LABELS,
    EAN_RE,
    can_compare,
    chain_label,
    count_text,
    ean_of,
    fmt_date,
    fmt_time_day_month,
    matches,
    month_bounds,
)

from . import bdr_savings, chains, countries
from .chart import (
    build_chart,
    build_deposit_chart,
    build_savings_chart,
    fmt_month_year,
    fmt_month_year_genitive,
    fmt_pln,
    parse_chart_query,
)
from .months import default_month, month_banner, month_nav, month_view
from .prices import TOP_MIN_SPEND, basket_view, price_rows, product_view, shrink_rows, top_changes
from .products import (
    MORE_STEP,
    coupon_cards,
    coupon_facts,
    coupon_rows,
    effect_view,
    import_status,
    other_rows,
    parse_limit,
    ranking_rows,
    reward_cards,
)
from .receipts import (
    TICKETS_LIMIT,
    chain_of,
    chain_pills,
    chain_where,
    detail_view,
    month_groups,
    parse_filter,
    product_rows,
    purchases_view,
)
from .rhythm import heatmap, map_points, store_rows
from .savings import savings_view
from .search_view import LIDL_CODE_RE, known_eans
from .search_view import rows as search_rows
from .status import FILTERS as STATUS_FILTERS
from .status import LEVELS as STATUS_LEVELS
from .status import Problem, Snapshot
from .status import build as build_status

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
INGRESS_PROXY = "172.30.32.2"
WARM_DELAY = 5  # s
CATALOG_SOURCES = ("receipt", "frisco", "biedronka")
PRODUCT_PARAMS = ("od", "do", "krok", "produkt", "miara", "zakres", "limit", "q")
RECEIPT_PARAMS = ("q", "konto", "sklep", "kraj", "od", "do", "limit", "siec")
# E6: kategorie produktu dla Budżetu Domowego i skąd się wzięły (brak = spożywcze do sprawdzenia)
PENDING_SHOWN = 30
CATEGORY_LABELS = {"food": "Spożywcze", "drugstore": "Drogeria", "kids": "Dla dzieci", "nonfood": "Inne"}
assert tuple(CATEGORY_LABELS) == CATEGORIES
CATEGORY_SOURCES = {
    None: "Do sprawdzenia",
    "ai": "Nadana przez AI",
    "claude": "Z przeglądu historii",
    "manual": "Ręcznie",
}

LOGIN_ERRORS = {
    "token_rejected": "Serwer logowania odrzucił kod: wygasł albo został już użyty. Zaloguj się od nowa.",
    "missing_auth_code": "Nie znalazłem kodu w wklejonym tekście. Skopiuj cały nagłówek Location.",
    "no_pending_login": "Sesja logowania wygasła (add-on był restartowany). Zaloguj się od nowa.",
    "no_loyalty_card": "Zalogowano, ale konto nie ma karty Lidl Plus.",
}
MESSAGES = {
    "connected": ("ok", "Konto połączone."),
    "checked": ("ok", "Połączenie działa."),
    "deleted": ("ok", "Konto usunięte."),
    "expired": ("err", "Sesja wygasła. Zaloguj to konto ponownie."),
    "offline": ("err", "Brak połączenia ze sklepem. Spróbuj za chwilę."),
    "store": ("ok", "Sklep zapisany. Ceny odczytam rano albo od razu przyciskiem."),
    "store_bad": ("err", "Nieznany sklep. Wybierz jeden z listy."),
    "shelf_ok": ("ok", "Ceny półkowe odczytane."),
    "shelf_none": ("err", "Najpierw wybierz sklep i połącz konto Biedronki."),
    "shelf_err": ("err", "Część cen nie została odczytana. Szczegóły w zakładce Status."),
    "shelf_busy": ("err", "Odczyt cen już trwa. Spróbuj za chwilę."),
    "pair_bad": ("err", "Nie zapisano pary: produkt nie pasuje do paragonów albo pary już nie ma."),
}


def _msg(m: str) -> dict[str, str] | None:
    """Komunikat z `?m=` dla szablonu (`kind`, `text`); None dla nieznanego klucza."""
    kind, text = MESSAGES.get(m, ("", ""))
    return {"kind": kind, "text": text} if text else None


def _savings_fetched(history: History) -> datetime | None:
    """Czas ostatniego udanego odświeżenia migawki Oszczędzania: ustawienie (nie wygasa), a dla baz sprzed
    1.9.1 dziennik (30 dni)."""
    if raw := history.get_setting(chain_savings.SAVINGS_FETCHED_KEY):
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            log.warning("Oszczędzanie: zły czas migawki w ustawieniach (%r)", raw)
    latest = history.events(datetime.now() - EVENTS_KEEP, area="savings", limit=1)
    return latest[0].ts if latest else None


def _login_error(err: Exception) -> str:
    if isinstance(err, LidlPlusCannotConnect):
        return "Brak połączenia ze sklepem. Zaloguj się od nowa, gdy sieć wróci."
    return LOGIN_ERRORS.get(str(err), "Logowanie nie powiodło się. Zaloguj się od nowa.")


async def warm_later(history: History) -> None:
    """Cache zakładek (E22.2) po starcie serwera, żeby panel odpowiadał od razu, a nie po ~3 s liczenia."""
    await asyncio.sleep(WARM_DELAY)
    history.warm()


def create_app(settings: Settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            service = LidlService(AccountStore(settings.accounts_dir), session)
            history = History(settings.data_dir / "history.db")
            service.item_keys = history.kaufland_item_keys
            history.reparse(parse_detail)  # paragony zapisane starszym parserem, z lokalnej kopii
            try:
                catalog.backfill_receipts(history)  # tylko gdy katalog bez obserwacji z paragonów
            except Exception:
                log.exception("Katalog cen: backfill z paragonów nieudany")
            history.log_event("system", "ok", f"Start add-onu {__version__}", {"version": __version__})
            feed = BudgetFeed(session, history, settings)

            async def after_import() -> None:
                await feed.refresh()
                try:
                    await pairs.propose(history, session, settings)
                except Exception:
                    log.exception("Pary produktów: propozycje nieudane")
                try:
                    await chain_savings.refresh_accounts(history, service)
                except Exception:
                    log.exception("Oszczędzanie Biedronki: odświeżenie kont nieudane")
                if can_compare(history.has_chains()):
                    try:
                        await chain_pairs.propose(history, session, settings)
                    except Exception:
                        log.exception("Pary sieci: propozycje nieudane")

            sync = HistorySync(
                service,
                history,
                after=after_import,
                extra_countries=settings.extra_countries,
                session=session,
                chain_of=lambda slug: service.store.get(slug).chain,
            )
            runner = CouponRunner(service, history)
            rewards = RewardsRunner(service)
            promotions = PromotionRunner(session, history)
            app.state.shelf_lock = asyncio.Lock()  # E30.4: ręczny odczyt i poranny nie biegną równolegle
            app.state.shelf_tasks = set()  # E6b.3b: zlecenia EAN w tle (referencje do czasu końca)

            async def morning_shelf() -> shelf_prices.RefreshResult | None:
                async with app.state.shelf_lock:
                    return await shelf_prices.refresh_morning(history, service)

            job = DailyJob(
                service.store,
                sync,
                runner,
                rewards,
                promotions,
                history,
                session,
                dry_run=not settings.auto_activate,
                shakeomat=(
                    (lambda: chain_savings.shake_accounts(history, service, date.today()))
                    if settings.biedronka_auto_shakeomat
                    else None
                ),
                shelf=morning_shelf,
            )

            app.state.service, app.state.history, app.state.sync = service, history, sync
            app.state.feed = feed
            app.state.promotions = promotions  # wyszukiwarka E31: promocje Lidla (`latest`)
            app.state.bdr_search = BiedronkaSearchCache()  # wyszukiwarka E31: zdalny katalog Biedronki
            app.state.runner, app.state.job, app.state.rewards = runner, job, rewards
            leaflet = LeafletRunner(session, history, settings) if settings.llm_enabled else None
            app.state.leaflet, app.state.started = leaflet, datetime.now()
            app.state.problems = []

            def problems() -> list[Problem]:
                found = build_status(status_snapshot(app.state), timeline=False).problems
                app.state.problems = found
                return found

            loops: list[asyncio.Task[Any]] = [
                asyncio.create_task(at_time_loop(settings.run_time, job)),
                asyncio.create_task(at_time_loop(EVENING, job.evening)),
                asyncio.create_task(at_time_loop(MONTHLY, job.monthly)),
                asyncio.create_task(hourly_loop(job.hourly, settings.run_time)),
                asyncio.create_task(job.refresh_rewards()),
                asyncio.create_task(alerts.loop(session, history, problems, settings.alert_notify)),
            ]
            frisco_fetch = frisco_feed.downloader(session)
            app.state.frisco_fetch = frisco_fetch
            app.state.catalog_dir = (
                settings.data_dir / "catalog"
            )  # poza repo; plik feedu kasowany po ingeście
            publisher: ha_mqtt.Publisher | None = None
            if not settings.dev:  # w dev/testach bez zapytań do Lidla i modelu przy starcie
                publisher = ha_mqtt.Publisher(history, version=__version__)
                loops.append(asyncio.create_task(publisher.run()))
                loops.append(
                    asyncio.create_task(frisco_feed.weekly_loop(history, frisco_fetch, app.state.catalog_dir))
                )
                loops.append(asyncio.create_task(warm_later(history)))
                # promocje od razu po restarcie, nie dopiero rano
                loops.append(asyncio.create_task(promotions.refresh()))
                loops.append(asyncio.create_task(refresh_all_store_geo(session, history)))  # mapa w Rytmie
                loops.append(asyncio.create_task(feed.refresh()))  # plik dla Budżetu po aktualizacji add-onu
                if leaflet is not None:
                    loops.append(asyncio.create_task(leaflet.run_forever()))
            try:
                yield
            finally:
                if publisher is not None:
                    await publisher.offline()
                for loop in loops:
                    loop.cancel()
                await asyncio.gather(*loops, return_exceptions=True)
                await sync.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.globals["chain_label"] = chain_label

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        peer = request.client.host if request.client else ""
        if request.url.path.startswith("/api/v1/"):  # most do Diety: token zamiast Ingressu
            if not settings.api_token:
                log.warning("API v1: 503, brak opcji api_token (peer %s)", peer)
                return Response(
                    "API wyłączone (brak opcji api_token).", 503, headers={"Cache-Control": "no-store"}
                )
            auth = request.headers.get("authorization", "")
            scheme, _, given = auth.partition(" ")
            if scheme.lower() != "bearer" or not hmac.compare_digest(
                given.strip().encode(), settings.api_token.encode()
            ):
                log.warning("API v1: 401, brak lub zły token (peer %s)", peer)
                return Response("Brak lub zły token.", 401, headers={"Cache-Control": "no-store"})
        elif not settings.dev and peer != INGRESS_PROXY:
            return Response("Dostęp tylko przez panel Home Assistant (Ingress).", 403)
        response = await call_next(request)
        if request.url.path.startswith("/static"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-store"
        return response

    def service(request: Request) -> LidlService:
        svc: LidlService = request.app.state.service
        return svc

    def base(request: Request) -> str:
        return request.headers.get("x-ingress-path", "").rstrip("/")

    def has_kaufland(request: Request) -> bool:
        return any(a.connected and a.chain == "kaufland" for a in service(request).store.list())

    def coupons_ctx(request: Request, chain: str, path: str) -> dict[str, Any]:
        """Karty kont jednej sieci i stan porannego sprawdzania (strony „Kupony” Lidla i Kauflanda)."""
        job: DailyJob = request.app.state.job
        history: History = request.app.state.history
        return {
            "clear_href": f"{base(request)}{path}",
            "cards": coupon_cards(service(request).store.list(), history, datetime.now(UTC), chain),
            "running": job.running,
            "last_check": fmt_time_day_month(job.last_check) if job.last_check else None,
            "run_time": settings.run_time.strftime("%H:%M"),
        }

    def render(request: Request, name: str, status_code: int = 200, **ctx: Any) -> Response:
        alert = bool(getattr(request.app.state, "problems", None))  # kropka przy zakładce Status (E23.3)
        chains_present = request.app.state.history.has_chains()
        multi_chain = can_compare(chains_present)  # chip „Sieci” (E28.4.2)
        return templates.TemplateResponse(
            request,
            name,
            {
                "base": base(request),
                "version": __version__,
                "alert": alert,
                "multi_chain": multi_chain,
                "bdr_tab": "biedronka" in chains_present,  # chip „Biedronka” w Kuponach (E28.5.2)
                "kl_tab": has_kaufland(request),  # chip „Kaufland” w Kuponach (E34 K3u)
                **ctx,
            },
            status_code=status_code,
        )

    def query_link(
        request: Request, path: str, params: dict[str, str], keys: tuple[str, ...], **over: object
    ) -> str:
        """Adres listy z bieżącymi parametrami `keys` nadpisanymi przez `over` (pusta = bez filtra)."""
        keep = {k: v for k, v in params.items() if k in keys}
        keep.update({k: str(v) for k, v in over.items()})
        keep = {k: v for k, v in keep.items() if v}
        return f"{base(request)}{path}?{urlencode(keep)}" if keep else f"{base(request)}{path}"

    def go(request: Request, path: str) -> RedirectResponse:
        return RedirectResponse(f"{base(request)}{path}", status_code=303)

    @app.get("/api/v1/purchases")
    async def api_purchases(request: Request, months: int = 12) -> Response:
        """Agregat zakupów dla Diety; token sprawdza middleware `guard`."""
        months = max(1, min(months, 60))
        history: History = request.app.state.history
        products = history.purchase_aggregates(months)
        return JSONResponse(
            {
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "months": months,
                "products": products,
            }
        )

    def catalog_view(request: Request, source: str, since: str, history_flag: int) -> Response:
        if source and source not in CATALOG_SOURCES:
            return JSONResponse({"detail": "Nieznane source."}, status_code=422)
        since_day: str | None = None
        if since:
            try:
                since_day = datetime.fromisoformat(since).date().isoformat()
            except ValueError:
                return JSONResponse({"detail": "Zły format since (ISO)."}, status_code=422)
        history: History = request.app.state.history
        products = history.catalog_products(since_day, source or None, bool(history_flag))
        return JSONResponse(
            {"generated_at": datetime.now().isoformat(timespec="seconds"), "products": products}
        )

    @app.get("/api/v1/catalog")
    async def api_catalog(request: Request, since: str = "", source: str = "", history: int = 0) -> Response:
        """Katalog cen dla Diety: produkty z ostatnimi obserwacjami per źródło; token sprawdza `guard`."""
        return catalog_view(request, source, since, history)

    @app.get("/api/v1/shelf")
    async def api_shelf(request: Request, store: str = "") -> Response:
        """Cache cen półkowych Biedronki (`shelf_prices`: ostatni odczyt per sklep i EAN) połączony po EAN
        z katalogiem; sklep domyślnie jak w /polka (ustawienie `biedronka_store`). Zlecenia EAN → E6b.3."""
        history: History = request.app.state.history
        store = store or history.get_setting("biedronka_store") or ""
        rows = history.shelf_list(store) if store else []
        known = {p["ean"]: p for p in history.catalog_products(eans={r.ean for r in rows})}
        items = [
            {
                "ean": r.ean,
                "price": r.price,
                "regular": r.regular,
                "omnibus": r.omnibus,
                "promo_from": r.promo_from,
                "promo_to": r.promo_to,
                "is_promotion": r.is_promotion,
                "card_only": r.card_only,
                "fetched_at": r.fetched_at,
                "stock": r.stock,
                "product": known.get(r.ean),
            }
            for r in rows
        ]
        absent = history.shelf_absent_list(store, datetime.now() - timedelta(days=shelf_prices.ABSENT_DAYS))
        return JSONResponse(
            {
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "store": store or None,
                "items": items,
                "absent": absent if store else [],
            }
        )

    @app.post("/api/v1/shelf")
    async def api_shelf_request(request: Request) -> Response:
        """Zlecenie odczytu cen półkowych po EAN (E6b.3b, Dieta): 202 i odczyt w tle pod `shelf_lock`;
        400 zły JSON/EAN, 409 `no_store`/`no_account`/`busy`. Token sprawdza `guard`."""
        try:
            body = await request.json()
        except ValueError:
            body = None
        raw = body.get("eans") if isinstance(body, dict) else None
        raw_store = body.get("store") if isinstance(body, dict) else None
        if (
            not isinstance(raw, list)
            or not 1 <= len(raw) <= 100
            or not all(isinstance(e, str) and shelf_prices.EAN_RE.fullmatch(e) for e in raw)
        ):
            return JSONResponse({"detail": "eans: lista 1–100 EAN-ów (8–13 cyfr)."}, status_code=400)
        if not (
            raw_store is None or (isinstance(raw_store, str) and shelf_prices.STORE_RE.fullmatch(raw_store))
        ):
            return JSONResponse(
                {"detail": "store: kod sklepu (1–32 znaki: litery, cyfry, _ lub -)."}, status_code=400
            )
        history: History = request.app.state.history
        store = raw_store or history.get_setting("biedronka_store") or ""
        if not store:
            return JSONResponse({"detail": "Brak sklepu Biedronki.", "reason": "no_store"}, status_code=409)
        slugs = chain_savings._bdr_slugs(service(request))
        if not slugs:
            return JSONResponse(
                {"detail": "Brak połączonego konta Biedronki.", "reason": "no_account"}, status_code=409
            )
        lock: asyncio.Lock = request.app.state.shelf_lock
        if lock.locked():
            return JSONResponse({"detail": "Odczyt cen już trwa.", "reason": "busy"}, status_code=409)
        svc = service(request)
        now = datetime.now()
        todo, n_fresh, n_absent = shelf_prices.partition_eans(
            history, store, raw, now
        )  # przed zajęciem zamka
        await lock.acquire()  # bez await między sprawdzeniem a zajęciem: zamek trzyma zadanie w tle

        async def run() -> None:
            try:
                api = await svc.chain_api(slugs[0])
                await shelf_prices.refresh_eans(history, api, store, todo, now=now)
            except Exception as err:  # zadanie w tle: nic nie wycieka, w logu tylko typ błędu
                log.warning("Zlecenie cen półkowych nieudane: %s", type(err).__name__)
                history.log_event(
                    "shelf",
                    "error",
                    "Ceny półkowe Biedronki (zlecenie): nieudane",
                    {"error": type(err).__name__},
                )
            finally:
                lock.release()

        task = asyncio.create_task(run())
        tasks: set[asyncio.Task[None]] = request.app.state.shelf_tasks
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return JSONResponse(
            {"accepted": len(todo), "skipped_fresh": n_fresh, "skipped_absent": n_absent}, status_code=202
        )

    @app.post("/api/v1/catalog/frisco/refresh")
    async def api_frisco_refresh(request: Request) -> Response:
        """Ręczne odświeżenie feedu Frisco; 409, gdy przebieg już trwa."""
        state = request.app.state
        res = await frisco_feed.refresh(state.history, state.frisco_fetch, state.catalog_dir)
        if res.busy:
            return JSONResponse({"detail": "Odświeżanie już trwa."}, status_code=409)
        if res.error:
            return JSONResponse(
                {"detail": "Pobranie feedu nieudane (szczegóły w dzienniku)."}, status_code=502
            )
        return JSONResponse({"products": res.products, "observations": res.observations})

    def status_snapshot(state: Any) -> Snapshot:
        history: History = state.history
        sync: HistorySync = state.sync
        accounts = state.service.store.list()
        db = settings.data_dir / "history.db"
        leaflet: LeafletRunner | None = state.leaflet
        return Snapshot(
            now=datetime.now(),
            started=state.started,
            version=__version__,
            run_time=settings.run_time,
            accounts=[(a.slug, a.display_label, a.connected) for a in accounts],
            events=history.events(datetime.now() - EVENTS_KEEP),
            progress={a.slug: sync.progress(a.slug) for a in accounts},
            daily_running=state.job.in_progress,
            leaflets=history.leaflet_progress(),
            refused=leaflet.refused if leaflet else set(),
            llm_enabled=settings.llm_enabled,
            tickets=history.ticket_count(),
            last_ticket=history.last_ticket_date(),
            db_bytes=db.stat().st_size if db.exists() else 0,
        )

    @app.get("/status")
    async def status(request: Request, obszar: str = "", part: str = "") -> Response:
        """Zakładka Status (E23); `part=live` — blok odświeżany, gdy coś trwa, `part=os` — sama oś czasu."""
        area = obszar if obszar in STATUS_FILTERS else ""
        view = build_status(status_snapshot(request.app.state), area, timeline=part != "live")
        request.app.state.problems = view.problems  # kropka przy zakładce od razu, nie po kwadransie
        name = {"live": "_status_live.html", "os": "_status_timeline.html"}.get(part, "status.html")
        return render(
            request,
            name,
            section="status",
            view=view,
            filters=STATUS_FILTERS,
            levels=STATUS_LEVELS,
            area=area,
        )

    @app.get("/healthz")
    async def healthz() -> PlainTextResponse:
        return PlainTextResponse("ok")

    @app.get("/konta")
    async def index(request: Request, m: str = "", a: str = "") -> Response:
        svc = service(request)
        return render(
            request,
            "index.html",
            section="konta",
            accounts=svc.store.list(),
            msg=_msg(m),
        )

    @app.get("/polka")
    async def shelf_page(request: Request, m: str = "") -> Response:
        history: History = request.app.state.history
        if "biedronka" not in history.has_chains():
            return Response("Brak paragonów Biedronki.", status_code=404)
        return render(
            request,
            "polka.html",
            section="polka",
            msg=_msg(m),
            shelf=shelf_view(history),
        )

    def shelf_view(history: History) -> dict[str, Any]:
        """Zakładka „Ceny półkowe” (E29.4): sklepy z paragonów, wybrany, wiek odczytu."""
        last = history.events(datetime.now() - EVENTS_KEEP, area="shelf", limit=1)
        return {
            "stores": history.biedronka_stores(),
            "current": history.get_setting("biedronka_store") or "",
            "read": last[0] if last else None,
        }

    @app.post("/polka/sklep")
    async def set_shelf_store(request: Request, store: str = Form("")) -> Response:
        history: History = request.app.state.history
        if store not in history.biedronka_stores():
            return go(request, "/polka?m=store_bad")
        history.set_setting("biedronka_store", store)
        return go(request, "/polka?m=store")

    @app.post("/polka/sprawdz")
    async def check_shelf(request: Request) -> Response:
        lock: asyncio.Lock = request.app.state.shelf_lock
        if lock.locked():  # trwa odczyt (ręczny albo poranny): drugi przebieg nie startuje
            return go(request, "/polka?m=shelf_busy")
        async with lock:
            try:
                result = await shelf_prices.refresh_morning(request.app.state.history, service(request))
            except LidlPlusAuthError:
                request.app.state.history.log_event(
                    "shelf", "error", "Ceny półkowe Biedronki: sesja wygasła", {"auth": True}
                )
                return go(request, "/konta?m=expired")
            except LidlPlusCannotConnect:
                return go(request, "/polka?m=offline")
            except LidlPlusError:
                return go(request, "/polka?m=shelf_err")
            if result is None:
                return go(request, "/polka?m=shelf_none")
            bad = result.failed or result.stock_failed or (result.skipped and not result.ok)
            return go(request, "/polka?m=shelf_err" if bad else "/polka?m=shelf_ok")

    @app.post("/accounts")
    async def add_account(request: Request, label: str = Form(...), chain: str = Form("lidl")) -> Response:
        try:
            slugify(label)
        except ValueError:
            return go(request, "/konta")
        account = service(request).store.create(label, chain if chain in CHAIN_LABELS else "lidl")
        return go(request, f"/accounts/{account.slug}/login")

    @app.get("/accounts/{slug}/login")
    async def login_page(request: Request, slug: str) -> Response:
        svc = service(request)
        try:
            account = svc.store.get(slug)
        except KeyError:
            return go(request, "/konta")
        return render(request, "login.html", account=account, auth_url=svc.begin_login(slug), error=None)

    @app.post("/accounts/{slug}/login")
    async def login_submit(request: Request, slug: str, pasted: str = Form(...)) -> Response:
        svc = service(request)
        try:
            account = svc.store.get(slug)
        except KeyError:
            return go(request, "/konta")
        try:
            await svc.finish_login(slug, pasted)
        except (LidlPlusError, LidlPlusAuthError) as err:
            log.warning("Logowanie konta %s nieudane: %s", slug, type(err).__name__)
            return render(
                request,
                "login.html",
                account=account,
                auth_url=svc.begin_login(slug),
                error=_login_error(err),
            )
        request.app.state.history.log_event(  # kasuje problem „sesja wygasła” w zakładce Status
            "account", "ok", f"Sesja {slug}: zalogowano", {"account": slug, "auth": False}
        )
        return go(request, "/konta?m=connected")

    @app.post("/accounts/{slug}/check")
    async def check(request: Request, slug: str) -> Response:
        try:
            await service(request).check(slug)
        except KeyError:
            return go(request, "/konta")
        except LidlPlusCannotConnect:
            return go(request, "/konta?m=offline")
        except LidlPlusError as err:
            log.warning("Sprawdzenie konta %s nieudane: %s", slug, type(err).__name__)
            request.app.state.history.log_event(
                "account", "error", f"Sesja {slug}: sprawdzenie nieudane ({type(err).__name__})",
                {"account": slug, "auth": isinstance(err, LidlPlusAuthError)},
            )  # fmt: skip
            return go(request, "/konta?m=expired")
        request.app.state.history.log_event(
            "account", "ok", f"Sesja {slug}: działa", {"account": slug, "auth": False}
        )
        return go(request, "/konta?m=checked")

    @app.post("/accounts/{slug}/delete")
    async def delete(request: Request, slug: str) -> Response:
        try:
            await service(request).delete(slug)
        except KeyError:
            pass
        return go(request, "/konta?m=deleted")

    def receipt_href(request: Request, ticket_id: str, product: str = "") -> str:
        query = f"?{urlencode({'produkt': product})}#szukany" if product else ""
        return f"{base(request)}/paragony/{quote(ticket_id, safe='')}{query}"

    def purchases_href(request: Request, art_id: str, q: str = "") -> str:
        query = f"?{urlencode({'q': q})}" if q else ""
        return f"{base(request)}/paragony/produkt/{quote(art_id, safe=':')}{query}"

    def prices_href(request: Request, art_id: str) -> str:
        return f"{base(request)}/ceny/produkt/{quote(art_id, safe=':')}"

    def category_href(request: Request, art_id: str) -> str:
        return f"{base(request)}/paragony/produkt/{quote(art_id, safe=':')}#kategoria"

    def spend_href(request: Request, art_id: str) -> str:
        return f"{base(request)}/produkty?{urlencode({'produkt': art_id, 'zakres': 'all'})}#wykres"

    def account_labels(request: Request) -> dict[str, str]:
        return {a.slug: a.label for a in service(request).store.list()}

    @app.get("/produkty")
    async def products(request: Request) -> Response:
        svc = service(request)
        history: History = request.app.state.history
        sync: HistorySync = request.app.state.sync
        params = dict(request.query_params)
        accounts = svc.store.list()
        status = import_status(sync, history, accounts)

        def link(**over: object) -> str:
            return query_link(request, "/produkty", params, PRODUCT_PARAMS, **over)

        ctx: dict[str, Any] = {"section": "produkty", "status": status, "accounts": accounts}
        if status["state"] != "empty":
            kpi = history.savings_kpi()
            first = date.fromisoformat(kpi.first_date) if kpi.first_date else None
            query = parse_chart_query(params, date.today(), first)
            ranking = history.ranking(start=query.start, end=query.end) if query.error is None else []
            q = params.get("q", "").strip()
            found = [p for p in ranking if matches(p.name, q)] if q else ranking
            limit = parse_limit(params.get("limit"))
            ctx.update(
                query=query,
                q=q,
                found=len(found),
                ranked=len(ranking),
                clear_href=link(q=""),
                rows=ranking_rows(found, limit, link, lambda a: purchases_href(request, a)),
                more_href=link(limit=limit + MORE_STEP) if len(found) > limit else None,
            )
            if request.headers.get("hx-target") == "wyniki":  # wyszukiwanie na żywo: tylko wyniki rankingu
                return render(request, "_ranking.html", **ctx)
            pending = history.pending_categories()  # E6.4: w Budżecie liczone jako spożywcze
            ctx.update(
                cat_pending=len(pending),
                cat_rows=[
                    {"name": name, "spend": fmt_pln(spend, 2), "href": category_href(request, code)}
                    for code, name, spend in pending[:PENDING_SHOWN]
                ],
            )
            chart = None
            deposit_chart = None
            product_summary = None
            range_totals = None
            if query.error is None:
                series = history.spend_series(query.start, query.end, query.step, query.art_id)
                weight_spend = sum(b.weight_spend for b in series)
                piece_spend = sum(b.spend for b in series) - weight_spend
                weighed = (
                    query.art_id is not None
                    and sum(b.weight for b in series) > 0
                    and weight_spend > piece_spend
                )
                unit = "kg" if weighed else "szt."
                chart = build_chart(series, query.step, query.metric, unit)
                if query.art_id is not None:
                    bought = sum(b.purchases for b in series)
                    weight_bought = sum(b.weight_purchases for b in series)
                    piece_bought = sum(b.piece_purchases for b in series)
                    kg = sum(b.weight for b in series)
                    pieces = sum(b.quantity for b in series)
                    parts = []
                    if kg > 0:
                        parts.append((f"{fmt_pln(weight_spend / kg, 2)} za kg", weight_bought, "na wagę"))
                    if pieces > 0:
                        parts.append(
                            (f"{fmt_pln(piece_spend / pieces, 2)} za szt.", piece_bought, "na sztuki")
                        )
                    product_summary = count_text(bought, "zakup", "zakupy", "zakupów")
                    if len(parts) == 1:
                        product_summary += f", średnio {parts[0][0]}"
                    elif parts:
                        product_summary += ", średnio " + ", ".join(f"{t} ({n} {f})" for t, n, f in parts)
                    if len(parts) == 2 and query.metric == "qty":
                        skipped, form = (piece_bought, "na sztuki") if weighed else (weight_bought, "na wagę")
                        product_summary += (
                            f", bez {count_text(skipped, 'zakupu', 'zakupów', 'zakupów')} {form}"
                        )
                if query.art_id is None and query.metric == "spend":
                    deposit_chart = build_deposit_chart(series, query.step)
                    totals = history.purchase_totals(query.start, query.end)
                    range_totals = {
                        "paid": fmt_pln(totals.paid),
                        "charged": fmt_pln(totals.charged),
                        "refunded": fmt_pln(totals.refunded),
                    }
            all_totals = history.purchase_totals()
            ctx.update(
                chart=chart,
                deposit_chart=deposit_chart,
                product_summary=product_summary,
                range_totals=range_totals,
                kpi_paid=fmt_pln(all_totals.paid, 2),
                kpi_charged=fmt_pln(all_totals.charged, 2),
                kpi_refunded=fmt_pln(all_totals.refunded, 2),
                kpi_dep_known=all_totals.with_deposits,
                product_name=query.art_id and (history.product_name(query.art_id) or query.art_id),
                all_products_href=link(produkt=""),
                rank_range=f"{fmt_date(query.start)} – {fmt_date(query.end)}",
                kpi_total=fmt_pln(kpi.total, 2),
                kpi_coupon_money=fmt_pln(kpi.coupons, 2),
                kpi_promo_money=fmt_pln(kpi.promotions, 2),
                kpi_last12=fmt_pln(kpi.last_12m, 2),
                kpi_tickets=kpi.tickets,
                kpi_with_details=kpi.with_details,
                kpi_unparsed=kpi.unparsed,
                kpi_coupons=kpi.coupons_used,
                pending_accounts=[
                    a
                    for a in accounts
                    if a.connected and history.ticket_count(a.slug) == 0 and not sync.progress(a.slug).running
                ],
                ok_text=(
                    f"Historia jest aktualna: {count_text(kpi.tickets, 'paragon', 'paragony', 'paragonów')}"
                    + (f" od {fmt_month_year_genitive(first)}" if first else "")
                    + ". Nowe pobieramy codziennie."
                ),
            )
        return render(request, "products.html", **ctx)

    @app.get("/produkty/laczenie/kandydaci.json")
    async def merge_candidates(request: Request) -> dict[str, list[dict[str, Any]]]:
        """E21.1: stare kody bez mostu i nowe bez historii — do jednorazowego dopasowania."""
        history: History = request.app.state.history
        return history.merge_candidates()

    @app.post("/produkty/laczenie/import")
    async def merge_import(request: Request) -> dict[str, int]:
        """E21.3: zastępuje połączenia parami `[{"old", "new"}, …]`; `[]` cofa wszystkie."""
        history: History = request.app.state.history
        pairs = await request.json()
        merges = history.set_merges((p["old"], p["new"]) for p in pairs)
        request.app.state.feed.export()
        return {"merges": merges}

    @app.get("/produkty/kategorie/kandydaci.json")
    async def category_candidates(request: Request) -> list[dict[str, Any]]:
        """E6: produkty z obecną kategorią — do jednorazowej klasyfikacji historii poza add-onem."""
        history: History = request.app.state.history
        return history.category_candidates()

    @app.post("/produkty/kategorie/import")
    async def category_import(request: Request) -> Response:
        """E6: kategorie `[{"art_id", "category"}, …]` ze źródłem `claude`; ręcznych nie nadpisuje."""
        history: History = request.app.state.history
        try:  # klucz `code` jak w kandydaci.json albo `art_id`
            rows = [(str(r.get("code") or r["art_id"]), str(r["category"])) for r in await request.json()]
            saved = history.set_categories(rows, "claude")
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            return JSONResponse({"error": f"{type(exc).__name__}: {exc}"}, status_code=422)
        request.app.state.feed.export()
        return JSONResponse({"saved": saved})

    @app.get("/ceny")
    async def prices(request: Request) -> Response:
        history: History = request.app.state.history
        params = dict(request.query_params)
        q = params.get("q", "").strip()
        order = "wydatki" if params.get("kolejnosc") == "wydatki" else "zmiana"
        limit = parse_limit(params.get("limit"))
        today = date.today()
        chains = history.has_chains()
        chain = chain_of(params.get("siec"), chains)

        def link(**over: object) -> str:
            return query_link(request, "/ceny", params, ("q", "kolejnosc", "limit", "siec"), **over)

        overview = history.price_overview(today, chain)
        changes = overview.changes
        found = [c for c in changes if matches(c.name, q)] if q else changes
        if order == "wydatki":
            found = sorted(found, key=lambda c: (-c.spend, c.name))
        ctx: dict[str, Any] = {
            "section": "ceny",
            "q": q,
            "order": order,
            "found": len(found),
            "compared": len(changes),
            "clear_href": link(q=""),
            "rows": price_rows(found[:limit], lambda a: prices_href(request, a)),
            "more_href": link(limit=limit + MORE_STEP) if len(found) > limit else None,
        }
        if request.headers.get("hx-target") == "ceny-wyniki":  # wyszukiwanie i kolejność na żywo: sama lista
            return render(request, "_prices_list.html", **ctx)
        ups, downs = top_changes(changes)
        ctx.update(
            has_history=history.ticket_count() > 0,
            basket=basket_view(overview),
            ups=price_rows(ups, lambda a: prices_href(request, a)),
            downs=price_rows(downs, lambda a: prices_href(request, a)),
            top_min_spend=TOP_MIN_SPEND,
            shrink=shrink_rows(history.shrinkflation(today, chain), lambda a: prices_href(request, a)),
            chains=chain_pills(chains, chain, lambda c: link(siec=c, limit="")),
            chain=chain,
        )
        return render(request, "prices.html", **ctx)

    @app.get("/ceny/produkt/{art_id}")
    async def product_prices(request: Request, art_id: str) -> Response:
        history: History = request.app.state.history
        today = date.today()
        prices = history.product_prices(art_id, today)
        if prices is None:
            return render(request, "prices_product.html", product=None, status_code=404)
        return render(
            request,
            "prices_product.html",
            product=product_view(prices, today),
            spend=spend_href(request, art_id),
            purchases=purchases_href(request, art_id),
        )

    @app.get("/paragony")
    async def receipts(request: Request) -> Response:
        history: History = request.app.state.history
        params = dict(request.query_params)
        labels = account_labels(request)
        q = params.get("q", "").strip()

        def link(**over: object) -> str:
            return query_link(request, "/paragony", params, RECEIPT_PARAMS, **over)

        ctx: dict[str, Any] = {"section": "paragony", "q": q, "clear_href": link(q="")}
        target = request.headers.get("hx-target")
        if target != "paragony-lista":  # filtry na żywo nie przeliczają wyników Szukaj
            found = history.ranking(query=q) if q else []
            ctx.update(
                found=len(found), products=product_rows(found, lambda a: purchases_href(request, a, q))
            )
        if target == "paragony-produkty":  # wyszukiwanie na żywo: tylko wyniki
            return render(request, "_receipts_products.html", **ctx)
        countries = history.countries()
        chains = history.has_chains()
        f, bad = parse_filter(params, set(labels), countries, chains)
        limit = parse_limit(params.get("limit"), TICKETS_LIMIT, cap=TICKETS_LIMIT * 100)
        tickets, total = ([], 0) if bad else history.tickets(f, limit)
        groups = month_groups(
            tickets,
            {} if bad else history.ticket_months(f),
            labels,
            lambda t: receipt_href(request, t),
            show_chain=len(chains) > 1,
        )
        ctx.update(
            f=f,
            bad=bad,
            od=params.get("od", ""),
            do=params.get("do", ""),
            groups=groups,
            total=total,
            filtered=f != ReceiptFilter(),
            more_href=link(limit=limit + TICKETS_LIMIT) if total > len(tickets) else None,
        )
        if target == "paragony-lista":  # filtry na żywo: tylko lista
            return render(request, "_receipts_list.html", **ctx)
        stores = history.stores()
        has_history = history.ticket_count() > 0
        return render(
            request,
            "receipts.html",
            **ctx,
            accounts=labels,
            stores=stores,
            has_history=has_history,
            countries=sorted(countries),
            chains=chain_pills(chains, f.chain),
        )

    @app.get("/miesiace")
    async def months(request: Request, m: str = "", siec: str = "") -> Response:
        history: History = request.app.state.history
        chains = history.has_chains()
        chain = chain_of(siec, chains)
        known = history.ticket_months(ReceiptFilter(chain=chain))
        today = date.today()
        if chain and m not in known:  # miesiąc bez zakupów w wybranej sieci: najnowszy z zakupami
            m = ""
        try:
            start, end = month_bounds(m)
        except ValueError:
            m = default_month(known, today) or ""
            if not m:
                return render(request, "months.html", section="miesiace", month=None)
            start, end = month_bounds(m)
        month = start.strftime("%Y-%m")

        def href(key: str, c: str | None = chain) -> str:
            return query_link(request, "/miesiace", {}, (), m=key, siec=c or "")

        summary = history.month_summary(month, chain)
        view = summary and month_view(
            summary,
            account_labels(request),
            min(known),
            today=today,
            product_href=lambda a: purchases_href(request, a),
            receipt_href=lambda t: receipt_href(request, t),
        )
        bounds = {"od": start.isoformat(), "do": end.isoformat()}
        month_receipts = query_link(request, "/paragony", {}, (), **bounds, siec=chain or "")
        return render(
            request,
            "months.html",
            section="miesiace",
            month=month,
            title=fmt_month_year(start),
            view=view,
            nav=month_nav(known, month, href),
            receipts=month_receipts,
            chains=chain_pills(chains, chain, lambda c: href(month, c or None)),
            chain=chain,
            where=chain_where(chain, chains),
        )

    @app.get("/rytm")
    async def rhythm(
        request: Request, konto: str = "", okres: str = "", miara: str = "", siec: str = ""
    ) -> Response:
        history: History = request.app.state.history
        labels = account_labels(request)
        chains = history.has_chains()
        start = None if okres == "all" else date.today() - timedelta(days=365)
        f = ReceiptFilter(
            account=konto if konto in labels else None, start=start, chain=chain_of(siec, chains)
        )

        def store_href(code: str) -> str:  # Paragony z tym samym kontem i okresem
            od = start.isoformat() if start else ""
            return query_link(
                request, "/paragony", {}, (), konto=f.account or "", sklep=code, od=od, siec=f.chain or ""
            )

        r, stores, spend = history.rhythm(f), history.stores(f), miara == "wydatki"
        ctx: dict[str, Any] = {
            "section": "rytm",
            "accounts": labels,
            "f": f,
            "spend": spend,
            "tickets": r.tickets,
            "timed": r.timed,
            "grid": heatmap(r, spend),
            "stores": store_rows(stores, labels, store_href),
            "points": map_points(stores, store_href),
            "chains": chain_pills(chains, f.chain),
        }
        if request.headers.get("hx-target") == "rytm-wyniki":  # filtry na żywo: tylko wyniki
            return render(request, "_rhythm_results.html", **ctx)
        return render(request, "rhythm.html", **ctx, has_history=history.ticket_count() > 0)

    @app.get("/oszczednosci")
    async def savings(request: Request, konto: str = "", okres: str = "", siec: str = "") -> Response:
        history: History = request.app.state.history
        labels = account_labels(request)
        chains = history.has_chains()
        start = None if okres == "all" else date.today() - timedelta(days=365)
        f = ReceiptFilter(
            account=konto if konto in labels else None, start=start, chain=chain_of(siec, chains)
        )
        result = history.savings_breakdown(f)
        ctx: dict[str, Any] = {
            "section": "oszczednosci",
            "accounts": labels,
            "f": f,
            "view": savings_view(result, lambda a: purchases_href(request, a)),
            "chart": build_savings_chart(result.months),
            "chains": chain_pills(chains, f.chain),
        }
        if request.headers.get("hx-target") == "oszczednosci-wyniki":  # filtry na żywo: tylko wyniki
            return render(request, "_savings_results.html", **ctx)
        return render(request, "savings.html", **ctx, has_history=history.ticket_count() > 0)

    @app.get("/paragony/produkt/{art_id}")
    async def receipt_product(request: Request, art_id: str, q: str = "") -> Response:
        history: History = request.app.state.history
        back = f"{base(request)}/paragony" + (f"?{urlencode({'q': q})}" if q else "")
        purchases = history.product_purchases(art_id)
        if not purchases:
            return render(request, "receipt_product.html", product=None, back=back, status_code=404)
        priced = any(
            p.line.quantity > 0 and p.line.unit_price > 0 for p in purchases
        )  # jak w `product_prices`
        return render(
            request,
            "receipt_product.html",
            product=purchases_view(
                purchases, account_labels(request), lambda t: receipt_href(request, t, art_id)
            ),
            back=back,
            prices_href=prices_href(request, art_id) if priced else None,
            spend_href=spend_href(request, art_id),
            category=history.category_of(art_id),
            category_labels=CATEGORY_LABELS,
            category_sources=CATEGORY_SOURCES,
            category_action=purchases_href(request, art_id) + "/kategoria",
        )

    @app.post("/paragony/produkt/{art_id}/kategoria")
    async def set_product_category(request: Request, art_id: str, category: str = Form(...)) -> Response:
        """E6.4: ręczna kategoria produktu; wygrywa z klasyfikacją historii i AI."""
        history: History = request.app.state.history
        if category in CATEGORIES and history.product_purchases(art_id):
            history.set_categories([(art_id, category)], "manual")
            request.app.state.feed.export()
        return RedirectResponse(category_href(request, art_id), status_code=303)

    @app.get("/paragony/{ticket_id}")
    async def receipt(request: Request, ticket_id: str, produkt: str = "") -> Response:
        history: History = request.app.state.history
        back = purchases_href(request, produkt) if produkt else f"{base(request)}/paragony"
        d = history.ticket(ticket_id)
        if d is None:
            return render(request, "receipt.html", receipt=None, back=back, status_code=404)
        raw = history.raw_detail(ticket_id) if d.ticket.chain == "kaufland" else None  # działy i punkty
        view = detail_view(
            d, account_labels(request), produkt or None, lambda a: purchases_href(request, a), raw
        )
        parts = history.receipt_parts(ticket_id) if d.lines else {}
        split = [(CATEGORY_LABELS[c], fmt_pln(v, 2)) for c, v in sorted(parts.items(), key=lambda p: -p[1])]
        return render(
            request, "receipt.html", receipt=view, back=back, from_product=bool(produkt), split=split
        )

    @app.get("/")  # widok domyślny panelu (E22.1)
    @app.get("/kupony")
    async def coupons(request: Request) -> Response:
        history: History = request.app.state.history
        job: DailyJob = request.app.state.job
        q = request.query_params.get("q", "").strip()
        ctx: dict[str, Any] = {
            "section": "kupony",
            "q": q,
            **coupons_ctx(request, "lidl", "/kupony"),
            "dry_run": job.dry_run,
            "rewards": reward_cards(request.app.state.rewards.last, date.today()),
        }
        target = request.headers.get("hx-target")
        if target == "kupony-konta":  # odświeżanie w trakcie sprawdzania: tylko karty kont
            return render(request, "_coupons_accounts.html", **ctx)
        regular = coupon_rows(history.coupon_candidates())
        ctx.update(
            effect=effect_view(history, service(request).store.list(), date.today(), datetime.now(UTC)),
            rows=[r for r in regular if matches(r["name"], q)],
            regular_total=len(regular),  # wiersze listy, też obserwowane spoza progu
            min_purchases=CANDIDATE_MIN_PURCHASES,
            **coupon_facts(regular),
            others=other_rows(history.other_products(q, {r["id"] for r in regular})) if q else [],
        )
        if target == "kupony-wyniki":  # wyszukiwanie na żywo: tylko wyniki
            return render(request, "_coupons_results.html", **ctx)
        # push podsumowania miesiąca otwiera stronę główną panelu, więc baner jest tutaj
        month = month_banner(lambda: history.ticket_months(ReceiptFilter()), date.today())
        return render(request, "coupons.html", **ctx, month=month)

    @app.get("/kaufland")
    async def kaufland_coupons_page(request: Request) -> Response:
        # odświeżanie htmx dostaje pustą stronę, nie przekierowanie: `hx-select` wyciąłby karty Lidla
        if not has_kaufland(request) and not request.headers.get("hx-request"):
            return go(request, "/kupony")
        ctx = coupons_ctx(request, "kaufland", "/kaufland")
        return render(request, "kaufland.html", section="kaufland", **ctx)

    @app.post("/kupony/{slug}/{promotion_id}/aktywuj")
    async def activate_coupon(request: Request, slug: str, promotion_id: str) -> Response:
        try:
            await request.app.state.runner.activate_one(slug, promotion_id)
        except LidlPlusError as err:
            log.warning("Ręczna aktywacja kuponu na koncie %s nieudana: %s", slug, err)
        try:
            chain = service(request).store.get(slug).chain
        except KeyError:  # konto usunięte w międzyczasie
            chain = "lidl"
        return go(request, f"/{'kaufland' if chain == 'kaufland' else 'kupony'}#kupony-{quote(slug)}")

    def toggled(request: Request, art_id: str) -> Response:
        """Po gwiazdce/przełączniku: htmx dostaje sam wiersz i liczniki (E22.3), bez JS — powrót na listę."""
        history: History = request.app.state.history
        regular = coupon_rows(history.coupon_candidates())
        row = next((r for r in regular if r["id"] == art_id), None)
        if row is None:  # gwiazdka zdjęta z produktu spoza listy: wraca do „Inne kupowane produkty”
            row = next(iter(other_rows([p for p in history.ranking() if p.art_id == art_id])), None)
        if row is None or not request.headers.get("hx-request"):
            return go(request, f"/kupony#p-{quote(art_id)}")
        return render(request, "_coupons_toggle.html", r=row, oob=True, **coupon_facts(regular))

    @app.post("/kupony/produkt/{art_id}")
    async def toggle_coupon(request: Request, art_id: str, enabled: str = Form(...)) -> Response:
        request.app.state.history.set_auto_activate(art_id, enabled == "1")
        return toggled(request, art_id)

    @app.post("/kupony/produkt/{art_id}/obserwuj")
    async def toggle_watched(request: Request, art_id: str, on: str = Form(...)) -> Response:
        request.app.state.history.set_watched(art_id, on == "1")
        return toggled(request, art_id)

    @app.get("/szukaj")
    async def search_page(request: Request, q: str = "", zdalne: str = "0") -> Response:
        history: History = request.app.state.history
        q = q.strip()
        slugs = chain_savings._bdr_slugs(service(request))
        remote: list[dict[str, Any]] = []
        error = ""
        remote_ok = bool(slugs) and len(q) >= 3
        wants_remote = remote_ok and zdalne == "1"
        if wants_remote:
            try:
                api = await service(request).chain_api(slugs[0])
                remote = await request.app.state.bdr_search.names(api, q)
            except LidlPlusAuthError:
                error = "Sesja wygasła — zaloguj ponownie w Konta"
            except LidlPlusError as err:
                log.warning("szukaj: katalog Biedronki niedostępny: %s", err)
                error = "Katalog Biedronki niedostępny"
        hits = search_all(
            history, q, today=date.today(), promos=request.app.state.promotions.latest, remote=remote
        )
        ctx: dict[str, Any] = {
            "q": q,
            "hits": search_rows(hits, history.watched_codes()),
            "error": error,
            "can_remote": remote_ok and not wants_remote,
        }
        if request.headers.get("hx-request"):
            return render(request, "_search_results.html", **ctx)
        return render(request, "search.html", section="szukaj", **ctx)

    @app.get("/szukaj/stan/{ean}")
    async def search_stock(request: Request, ean: str) -> Response:
        history: History = request.app.state.history
        if not EAN_RE.fullmatch(ean) or ean not in known_eans(history):
            return Response("Nie znam tego produktu.", status_code=404)
        store = history.get_setting("biedronka_store")
        slugs = chain_savings._bdr_slugs(service(request))
        if not store:
            return render(request, "_search_stan.html", ean=ean, msg="Wybierz sklep w Ceny półkowe")
        if not slugs:
            return render(request, "_search_stan.html", ean=ean, msg="Połącz konto Biedronki w Konta")
        lock: asyncio.Lock = request.app.state.shelf_lock
        if lock.locked():  # trwa odczyt (ręczny albo poranny): nie czekamy na zamek w widoku
            return render(request, "_search_stan.html", ean=ean, msg="Trwa odczyt cen, spróbuj za chwilę")
        async with lock:
            try:
                api = await service(request).chain_api(slugs[0])
                price_raw, stock_raw = await asyncio.gather(
                    api.product_price(store, ean), api.product_stock(store, ean)
                )
                price = shelf_prices.parse_price(store, ean, price_raw, datetime.now())
                stock = shelf_prices.parse_stock(stock_raw)
            except LidlPlusAuthError:
                return render(
                    request, "_search_stan.html", ean=ean, msg="Sesja wygasła — zaloguj ponownie w Konta"
                )
            except (LidlPlusError, ValueError) as err:
                log.warning("szukaj: odczyt stanu %s nieudany: %r", ean, err)
                return render(request, "_search_stan.html", ean=ean, msg="Nie udało się odczytać")
        return render(
            request,
            "_search_stan.html",
            ean=ean,
            msg="",
            price_txt=fmt_pln(price.price, 2) if price and price.price is not None else "",
            regular_txt=fmt_pln(price.regular, 2) if price and price.regular is not None else "",
            stock_txt={"yes": "jest", "low": "mało", "no": "brak"}.get(stock or "", ""),
        )

    @app.post("/szukaj/obserwuj")
    async def search_watch(request: Request, key: str = Form(...), on: str = Form(...)) -> Response:
        history: History = request.app.state.history
        code = ean_of(key)
        if not ((code and code in known_eans(history)) or LIDL_CODE_RE.fullmatch(key)):
            return Response("Nieznany produkt.", status_code=400)
        history.set_watched(key, on == "1")
        return render(request, "_search_star.html", r={"watch_key": key, "watched": on == "1"})

    @app.get("/kraje")
    async def countries_page(request: Request) -> Response:
        history: History = request.app.state.history
        return render(
            request,
            "countries.html",
            section="kraje",
            extra_countries=settings.extra_countries,
            llm_enabled=settings.llm_enabled,
            **countries_ctx(history),
        )

    def countries_ctx(history: History) -> dict[str, Any]:
        proposals = countries.proposal_cards(history)
        approved, rejected = (
            countries.decided_rows(history, "approved"),
            countries.decided_rows(history, "rejected"),
        )
        lines = history.pair_lines()
        return {
            "proposals": proposals,
            "approved": approved,
            "rejected": rejected,
            "any_foreign": bool(proposals or approved or rejected),
            "comparison": countries.compare(
                lines, history.pl_price_history({ln.pl_art_id for ln in lines}), history.foreign_line_counts()
            ),
        }

    @app.get("/kraje/szukaj")
    async def countries_search(request: Request, country: str = "", name: str = "", q: str = "") -> Response:
        history: History = request.app.state.history
        return render(
            request,
            "_countries_search.html",
            country=country,
            foreign_name=name,
            q=q.strip(),
            results=countries.search(history, q),
        )

    @app.post("/kraje/para")
    async def countries_pair(
        request: Request,
        country: str = Form(...),
        foreign_name: str = Form(...),
        action: str = Form(...),
        pl_art_id: str = Form(""),
    ) -> Response:
        history: History = request.app.state.history
        known = {(c, n) for c, n, _ in history.pair_pending()} | {
            (r["country"], r["foreign_name"]) for r in history.pair_list("proposed")
        }
        if action in ("approve", "reject") and (country, foreign_name) not in known:
            action = ""  # tylko nazwy z paragonów zagranicznych, bez śmieciowych wierszy
        if action == "approve":
            if countries.has_catalog_item(history, pl_art_id):
                history.pair_propose(country, foreign_name, [])  # ręczna para bez propozycji AI
                history.pair_decide(country, foreign_name, "approved", pl_art_id)
        elif action == "reject":
            history.pair_propose(country, foreign_name, [])
            history.pair_decide(country, foreign_name, "rejected")
        elif action == "undo":
            history.pair_decide(country, foreign_name, "proposed")
        if not request.headers.get("hx-request"):
            return go(request, "/kraje")
        return render(request, "_countries_body.html", **countries_ctx(history))

    @app.post("/kraje/sprawdz")
    async def countries_check(request: Request) -> Response:
        history: History = request.app.state.history
        for account in service(request).store.list():
            if account.connected and history.ticket_count(account.slug) > 0:
                request.app.state.sync.start(
                    account.slug, full=False, countries=(COUNTRY, *settings.extra_countries)
                )
        if not request.headers.get("hx-request"):
            return go(request, "/kraje")
        return Response(
            '<p class="meta" role="status">Import trwa… Propozycje pojawią się po jego zakończeniu.</p>'
        )

    def chains_ctx(history: History, kat: str | None = None, m: str = "") -> dict[str, Any]:
        all_pairs = history.chain_pair_list()  # raz na żądanie (każde wywołanie skanuje ceny)
        proposals = chains.proposal_cards(history, all_pairs)
        approved, rejected = (
            chains.decided_rows(history, "approved", all_pairs),
            chains.decided_rows(history, "rejected", all_pairs),
        )
        return {
            "msg": _msg(m),
            "chains_of": chains.chains_of(history.has_chains()),
            "kat": kat or "",  # htmx-owe formularze par niosą filtr dalej (E28.6)
            "proposals": proposals,
            "approved": approved,
            "rejected": rejected,
            "any_pairs": bool(proposals or approved or rejected),
            "comparison": chains.comparison_view(
                history, chains.category_filter(kat), date.today(), all_pairs
            ),
        }

    def chains_history(request: Request) -> History | None:
        """Zakładka „Sieci” porównuje inne sieci z Lidlem: potrzebny Lidl i druga sieć."""
        history: History = request.app.state.history
        return history if can_compare(history.has_chains()) else None

    @app.get("/sieci")
    async def chains_page(request: Request, kat: str | None = None, m: str = "") -> Response:
        history = chains_history(request)
        if history is None:
            return Response("Brak paragonów z drugiej sieci.", status_code=404)
        return render(
            request,
            "chains.html",
            section="sieci",
            llm_enabled=settings.llm_enabled,
            **chains_ctx(history, kat, m),
        )

    @app.get("/biedronka")
    async def bdr_savings_page(request: Request, m: str | None = None) -> Response:
        history: History = request.app.state.history
        if "biedronka" not in history.has_chains():
            return Response("Brak konta Biedronki.", status_code=404)
        return render(
            request,
            "bdr_savings.html",
            section="biedronka",
            view=bdr_savings.build(
                history.savings_list(),
                date.today(),
                _savings_fetched(history),
                drawn=chain_savings.load_drawn(history, date.today()),
            ),
            message=bdr_savings.MESSAGES.get(m or ""),
            auto_shakeomat=settings.biedronka_auto_shakeomat,
        )

    def shake_card(request: Request, flash: tuple[str, str] | None = None) -> Response:
        history: History = request.app.state.history
        view = bdr_savings.build(
            history.savings_list(),
            date.today(),
            _savings_fetched(history),
            drawn=chain_savings.load_drawn(history, date.today()),
        )
        return render(
            request,
            "_bdr_shake.html",
            view=view,
            flash=flash,
            auto_shakeomat=settings.biedronka_auto_shakeomat,
        )

    @app.get("/biedronka/shakeomat/karta")
    async def bdr_shake_card(request: Request) -> Response:
        """Świeża karta Shakeomatu (skrypt woła ją o czasie odblokowania przycisku)."""
        if "biedronka" not in request.app.state.history.has_chains():
            return Response("Brak konta Biedronki.", status_code=404)
        return shake_card(request)

    @app.post("/biedronka/shakeomat")
    async def bdr_shakeomat(request: Request) -> Response:
        history: History = request.app.state.history
        if "biedronka" not in history.has_chains():
            return Response("Brak konta Biedronki.", status_code=404)
        results = await chain_savings.shake_accounts(history, service(request), date.today())
        if not results:
            code = "shake_noacc"
        elif any(r.failed for r in results):
            code = "shake_err"
        elif any(r.done for r in results):
            code = "shake_ok"
        elif any(r.skipped for r in results):
            code = "shake_wait"
        else:
            code = "shake_none"
        if request.headers.get("hx-request"):  # wynik od razu na karcie, bez przeładowania strony
            level, text = bdr_savings.MESSAGES[code]
            new = [name for r in results for name in r.new_offers]
            if new:
                text += f" Nowa oferta: {', '.join(new)}."
            return shake_card(request, (level, text))
        return go(request, f"/biedronka?m={code}")

    @app.get("/sieci/szukaj")
    async def chains_search(request: Request, b: str = "", q: str = "") -> Response:
        history = chains_history(request)
        if history is None:
            return Response("Brak paragonów z drugiej sieci.", status_code=404)
        return render(
            request, "_chains_search.html", b_art_id=b, q=q.strip(), results=chains.search(history, q)
        )

    @app.post("/sieci/para")
    async def chains_pair(
        request: Request,
        b_art_id: str = Form(...),
        action: str = Form(...),
        lidl_art_id: str = Form(""),
        kat: str = Form(""),
    ) -> Response:
        history = chains_history(request)
        if history is None:
            return Response("Brak paragonów z drugiej sieci.", status_code=404)
        if action not in ("approve", "reject", "undo", "restore"):
            return Response("Nieznana akcja pary.", status_code=400)
        if action in ("approve", "reject") and not chains.is_known_product(history, b_art_id):
            ok = False  # tylko produkty z paragonów Biedronki i Kauflanda, bez śmieciowych wierszy
        elif action == "approve":
            if chains.has_lidl_item(history, lidl_art_id):  # tylko produkt Lidla, nie kod innej sieci
                history.chain_pair_propose(b_art_id, [])  # ręczna para bez propozycji AI
                ok = history.chain_pair_decide(b_art_id, "approve", lidl_art_id)
            else:
                ok = False
        elif action == "reject":
            history.chain_pair_propose(b_art_id, [])
            ok = history.chain_pair_decide(b_art_id, "reject")
        else:
            ok = history.chain_pair_decide(b_art_id, action)
        if not ok:
            log.warning("Sieci: para %s, akcja %s odrzucona", b_art_id, action)
        m = "" if ok else "pair_bad"
        if not request.headers.get("hx-request"):
            return go(request, f"/sieci?m={m}" if m else "/sieci")
        return render(request, "_chains_body.html", **chains_ctx(history, kat, m))

    @app.post("/accounts/{slug}/history")
    async def start_history(request: Request, slug: str) -> Response:
        try:
            account = service(request).store.get(slug)
        except KeyError:
            return go(request, "/konta")
        if not account.connected:
            return go(request, "/konta?m=expired")
        request.app.state.sync.start(slug, full=True)
        return go(request, "/produkty")

    @app.post("/history/resume")
    async def resume_history(request: Request) -> Response:
        history: History = request.app.state.history
        for account in service(request).store.list():
            if account.connected and history.ticket_count(account.slug) > 0:
                request.app.state.sync.start(account.slug, full=True)
        return go(request, "/produkty")

    return app
