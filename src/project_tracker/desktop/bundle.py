from base64 import b64encode
from hashlib import sha256
from pathlib import Path
import sys


def document():
    base = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[3]
    assets = base / "frontend/dist"
    js = (assets / "app.js").read_text("utf-8").replace("</script", "<\\/script")
    css = (assets / "app.css").read_text("utf-8")
    digest = b64encode(sha256(js.encode()).digest()).decode()
    policy = (f"default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; "
              "base-uri 'none'; form-action 'none'; frame-src 'none'; connect-src 'none'")
    return (f'<!doctype html><html lang="ru"><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
            f'<style>{css}</style><body><div id="root"></div><script>{js}</script></body></html>')
