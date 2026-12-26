"""Command line: `lazy-traveler serve` (more commands come with M2 and M3)."""

import argparse

import uvicorn

from lazy_traveler.config import get_settings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="lazy-traveler")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the web app")
    serve.add_argument("--host", help="default: LT_HOST or 127.0.0.1")
    serve.add_argument("--port", type=int, help="default: LT_PORT or 8090")
    serve.add_argument("--reload", action="store_true", help="restart on code changes (development)")
    sub.add_parser("build-reference", help="rebuild the reference data from data/raw and data/curated")
    rr = sub.add_parser("refresh-routes", help="refresh the route network (sends requests to the operators)")
    rr.add_argument("operators", nargs="*", help="default: ryanair wizzair easyjet flixbus")
    rr.add_argument("--pairs", type=int, default=200, help="Trenitalia city pairs to probe (default 200)")
    rr.add_argument("--city", help="Trenitalia: only this starting city's pairs, e.g. milan")
    rr.add_argument(
        "--first-pass", type=int, help="Trenitalia: pairs per batch while some pair was never probed"
    )
    lc = sub.add_parser("live-check", help="a few real requests per operator, to see the adapters still work")
    lc.add_argument("operators", nargs="*", help="default: all")
    lc.add_argument("--city", default="milan", help="starting city id (default milan)")
    bk = sub.add_parser("backup", help="copy the database to data/backups (keeps the newest 7)")
    bk.add_argument("--keep", type=int, default=7)
    se = sub.add_parser("search", help="run one search in the terminal (sends real requests)")
    se.add_argument("--from", dest="origin", required=True, help="starting city, e.g. milan")
    se.add_argument("--to", default="", help="destination city (optional)")
    se.add_argument("--out", required=True, help="departure date, YYYY-MM-DD")
    se.add_argument("--back", default="", help="return date, YYYY-MM-DD (not with --one-way)")
    se.add_argument("--one-way", action="store_true", help="no return")
    se.add_argument("--out-hours", default="0-24", help="e.g. 8-14")
    se.add_argument("--back-hours", default="0-24")
    se.add_argument("--min-km", default="100")
    se.add_argument("--types", default="plane,train,bus")
    se.add_argument("--max", default="40")
    args = parser.parse_args(argv)

    if args.command == "serve":
        settings = get_settings()
        uvicorn.run(
            "lazy_traveler.app:create_app",
            factory=True,
            host=args.host or settings.host,
            port=args.port or settings.port,
            reload=args.reload,
            log_level=settings.log_level.lower(),
        )
    elif args.command == "build-reference":
        from lazy_traveler.refdata.build import build
        from lazy_traveler.refdata.paths import DataPaths

        settings = get_settings()
        paths = DataPaths(settings.data_dir)
        totals = build(paths, settings.db_path)
        print(f"wrote {settings.db_path} and {paths.review}")
        print("\n".join(totals))
    elif args.command == "refresh-routes":
        refresh_routes(args.operators, args.pairs, args.city, args.first_pass)
    elif args.command == "live-check":
        live_check(args.operators, args.city)
    elif args.command == "backup":
        from lazy_traveler.ops.backup import backup

        settings = get_settings()
        print(backup(settings.db_path, settings.data_dir / "backups", args.keep))
    elif args.command == "search":
        search(args)


def live_check(operators: list[str], city: str) -> None:
    from lazy_traveler.providers import all_providers
    from lazy_traveler.providers.live_check import report, run

    known = list(all_providers())
    if bad := set(operators) - set(known):
        raise SystemExit(f"unknown operator(s): {', '.join(sorted(bad))}; choose from {', '.join(known)}")
    results = run(get_settings().db_path, city, operators or known)
    print(report(results))
    if any(r.status == "error" for r in results):
        raise SystemExit(1)


def refresh_routes(
    operators: list[str], pairs: int, city: str | None = None, first_pass: int | None = None
) -> None:
    import asyncio

    from lazy_traveler.db import connect
    from lazy_traveler.routes.refresh import NETWORK_OPERATORS, Options, refresh

    settings = get_settings()
    known = {*NETWORK_OPERATORS, "trenitalia"}
    if bad := set(operators) - known:
        raise SystemExit(
            f"unknown operator(s): {', '.join(sorted(bad))}; choose from {', '.join(sorted(known))}"
        )
    con = connect(settings.db_path)
    try:
        runs = asyncio.run(
            refresh(con, operators or list(NETWORK_OPERATORS), Options(), pairs, city, first_pass)
        )
    finally:
        con.close()
    for r in runs:
        print(f"{r.operator:<11} {r.status:<8} {r.routes_found:>5} routes {r.requests:>5} requests  {r.note}")
    if any(r.status != "ok" for r in runs):
        raise SystemExit(1)


if __name__ == "__main__":
    main()


def search(args: argparse.Namespace) -> None:
    import asyncio

    from lazy_traveler.app import load_origins
    from lazy_traveler.search.engine import Searcher, display
    from lazy_traveler.search.validation import Invalid, validate

    settings = get_settings()
    (of, ot), (bf, bt) = args.out_hours.split("-"), args.back_hours.split("-")
    params = {"from": args.origin, "to": args.to, "oneway": "1" if args.one_way else "", "out": args.out, "back": args.back, "out_from": of, "out_to": ot,
              "back_from": bf, "back_to": bt, "min_km": args.min_km, "types": args.types, "max": args.max}  # fmt: skip
    try:
        query = validate(params, load_origins(settings), max_cap=settings.max_results_cap,
                         destinations=load_origins(settings, destinations=True))  # fmt: skip
    except Invalid as e:
        raise SystemExit("\n".join(f"{k}: {v}" for k, v in e.errors.items())) from None

    async def run() -> None:
        searcher = Searcher(settings)
        try:
            async for snap in searcher.search(query):
                if not snap.final:
                    continue
                for i, t in enumerate(snap.trips, 1):
                    print(f"{i:>3}. {t.city_name:<22} {t.distance_km:>5.0f} km  €{t.total_eur}")
                    for leg in t.legs:
                        arr = f"{leg.arrival:%H:%M}" if leg.arrival else "?"
                        kind = " from" if leg.price_kind == "from" else ""
                        print(
                            f"       {leg.direction:<4} {display(leg.operator):<10} {leg.from_hub} → {leg.to_hub} "
                            f"{leg.departure:%a %H:%M}→{arr} €{leg.price_eur}{kind}"
                        )
                print(f"\n{snap.requests} requests, {snap.seconds:.1f} s")
                for st in snap.statuses:
                    print(
                        f"  {st.message(display(st.operator))} — {st.requests} sent, {st.cached} cached, "
                        f"{st.failed} failed, {st.skipped} skipped{'; ' + st.error if st.error else ''}"
                    )
        finally:
            await searcher.aclose()

    asyncio.run(run())
