from __future__ import annotations

import argparse

import uvicorn

from observability import instrument_app, setup_logging
from presentation.app_creator import AppCreator

setup_logging("priem-service")


def create_app():
    app = (
        AppCreator()
        .register_routers()
        .register_security_middleware()
        .register_cors_middleware()
        .get_app()
    )
    instrument_app(app)
    return app


app = create_app()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run priem-iptip backend")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()
    uvicorn.run("main:app", host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
