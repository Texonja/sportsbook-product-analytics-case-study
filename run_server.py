"""Render the dashboard in isolation before the launcher opens a server port."""
from pathlib import Path


def main():
    app_path = Path(__file__).resolve().with_name("app.py")
    if not app_path.is_file():
        raise FileNotFoundError(f"Application does not exist: {app_path}")
    print("Loading libraries and checking the dashboard...", flush=True)
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(str(app_path), default_timeout=120).run()
    if app.exception:
        raise RuntimeError("Dashboard failed: " + "; ".join(str(e.message) for e in app.exception))
    if not len(app.main):
        raise RuntimeError("Dashboard rendered no content.")
    print("Dashboard check passed.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
