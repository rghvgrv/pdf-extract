"""uv run python -m ui [--port N] -> http://127.0.0.1:8765 (local only)."""
import argparse

from ui import config


def main():
    ap = argparse.ArgumentParser(description="PDF Extract web UI (local only)")
    ap.add_argument("--port", type=int, default=config.PORT)
    args = ap.parse_args()
    import uvicorn
    from ui.server.app import create_app
    print(f"PDF Extract UI: http://{config.HOST}:{args.port}", flush=True)
    uvicorn.run(create_app(), host=config.HOST, port=args.port)


if __name__ == "__main__":      # the worker is spawned: importing this module must not start a server
    main()
