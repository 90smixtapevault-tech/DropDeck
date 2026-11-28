"""Entry point of the bundled .app. --selftest runs the real models inside the built app."""
import json, multiprocessing, os, sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())  # model downloads inside a frozen app
    from dropdeck.core import HOME
    if sys.stdout is None or sys.stderr is None or not sys.stdout.isatty() and "--selftest" not in sys.argv:
        sys.stdout = sys.stderr = open(HOME / "dropdeck.log", "a", buffering=1)
    if "--selftest" in sys.argv:
        from dropdeck.selftest import run
        sys.exit(run())
    import dropdeck.__main__  # noqa: F401  (starts the app)
