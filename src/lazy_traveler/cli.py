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


if __name__ == "__main__":
    main()
