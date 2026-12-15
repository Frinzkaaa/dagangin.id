from __future__ import annotations

import os
import sys

from app import create_app


def main() -> None:
    flask_app = create_app()
    web_mode = "--web" in sys.argv

    if not web_mode:
        try:
            import webview

            webview.create_window(
                "Dagangin - Aplikasi POS Desktop",
                flask_app,
                width=1240,
                height=760,
                min_size=(1024, 660),
            )
            webview.start()
            return
        except ImportError:
            print("pywebview belum terpasang — menjalankan mode browser lokal.")

    port = int(os.getenv("APP_PORT", "5000"))
    print(f"Dagangin berjalan di http://127.0.0.1:{port}")
    flask_app.run(host="127.0.0.1", port=port, debug=False)


if __name__ == "__main__":
    main()
