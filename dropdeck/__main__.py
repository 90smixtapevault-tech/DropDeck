import os, sys, threading, time, webbrowser
from werkzeug.serving import make_server
from .server import app, TOKEN


def smoke(window):
    deadline = time.time() + 60
    while time.time() < deadline and not smoke.ok:
        time.sleep(1)
        # the model status text is only filled in after the page has talked to the server
        smoke.ok = bool(window.evaluate_js("document.getElementById('models')?.textContent.length > 0"))
    print("WINDOW", "PASS" if smoke.ok else "FAIL", flush=True)
    window.destroy()


smoke.ok = False


def main():
    try:
        os.nice(5)  # be polite to the rest of the system
    except OSError:
        pass
    srv = make_server("127.0.0.1", int(os.environ.get("DROPDECK_PORT", 0)), app, threaded=True)
    url = f"http://127.0.0.1:{srv.server_port}/#{TOKEN}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        import webview
    except ImportError:
        print("Open", url)
        webbrowser.open(url)
        threading.Event().wait()
    else:
        window = webview.create_window("DropDeck", url, width=1280, height=860, min_size=(900, 600))
        if os.environ.get("DROPDECK_SMOKE"):  # automated check that the real window loads the UI
            webview.start(smoke, window)
            sys.exit(0 if smoke.ok else 1)
        webview.start()


main()
