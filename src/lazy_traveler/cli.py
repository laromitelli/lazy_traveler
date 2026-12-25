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
    lc = sub.add_parser("live-check", help="a few real requests per operator, to see the adapters still work")
    lc.add_argument("operators", nargs="*", help="default: all")
    lc.add_argument("--city", default="milan", help="starting city id (default milan)")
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
        refresh_routes(args.operators, args.pairs)
    elif args.command == "live-check":
        live_check(args.operators, args.city)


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


def refresh_routes(operators: list[str], pairs: int) -> None:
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
        runs = asyncio.run(refresh(con, operators or list(NETWORK_OPERATORS), Options(), pairs))
    finally:
        con.close()
    for r in runs:
        print(f"{r.operator:<11} {r.status:<8} {r.routes_found:>5} routes {r.requests:>5} requests  {r.note}")
    if any(r.status != "ok" for r in runs):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
