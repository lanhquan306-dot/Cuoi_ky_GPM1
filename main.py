"""Launch ExecScreen in the default browser."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from threading import Timer

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from execscreen.config import load_dotenv_if_present


def main() -> None:
    import uvicorn
    import webbrowser

    parser = argparse.ArgumentParser(description="Khoi dong giao dien ExecScreen.")
    parser.add_argument(
        "--source",
        choices=("auto", "neo", "mock"),
        help="Nguon du lieu: auto (mac dinh, uu tien NEO that), neo (chi NEO), mock (du lieu mo phong).",
    )
    parser.add_argument("--host", help="Dia chi may chu (mac dinh EXECSCREEN_HOST hoac 127.0.0.1).")
    parser.add_argument("--port", type=int, help="Cong (mac dinh EXECSCREEN_PORT hoac 8000).")
    args = parser.parse_args()

    load_dotenv_if_present()
    if args.source:
        os.environ["EXECSCREEN_SOURCE"] = args.source
    source = os.environ.get("EXECSCREEN_SOURCE", "auto").lower()
    host = args.host or os.environ.get("EXECSCREEN_HOST", "127.0.0.1")
    port = args.port or int(os.environ.get("EXECSCREEN_PORT", "8000"))
    url = f"http://{host}:{port}/"

    def open_browser() -> None:
        if not webbrowser.open(url):
            print(f"Could not open a browser automatically. Open this URL: {url}")

    print(f"ExecScreen is running at {url} (source={source}, press Ctrl+C to stop).")
    timer = Timer(1.0, open_browser)
    timer.daemon = True
    timer.start()
    uvicorn.run("execscreen.app.main:app", host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
