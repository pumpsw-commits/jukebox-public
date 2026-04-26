# -*- coding: utf-8 -*-
"""JUKEBOX INTEGRATED SERVER
- Mobile player (main): /
- Admin tool:           /admin
- Vocal scorer (web):   /scorer
"""
import os
import sys
import io

# [Encoding Fix] Windows Console Output (UTF-8)
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

import socket
from flask import Flask

# Core Modules
from jukebox_core.db import DatabaseManager
from jukebox_core.config import init_ai

# Routes
from routes.mobile import mobile_bp

try:
    from routes.desktop import desktop_bp
    HAS_DESKTOP = True
except ImportError as _e:
    print(f"[STARTUP] desktop blueprint disabled: {_e}", flush=True)
    HAS_DESKTOP = False

try:
    from routes.scorer_web import scorer_bp
    HAS_SCORER = True
except ImportError as _e:
    print(f"[STARTUP] scorer blueprint disabled: {_e}", flush=True)
    HAS_SCORER = False

app = Flask(__name__)
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "jukebox_change_me_in_production")
app.config["JSON_AS_ASCII"] = False
app.config["JSONIFY_MIMETYPE"] = "application/json; charset=utf-8"


@app.after_request
def _json_utf8(response):
    if response.content_type and "application/json" in response.content_type:
        response.content_type = "application/json; charset=utf-8"
    return response


# Blueprint Registration
app.register_blueprint(mobile_bp, url_prefix="/")
if HAS_DESKTOP:
    app.register_blueprint(desktop_bp, url_prefix="/admin")
if HAS_SCORER:
    app.register_blueprint(scorer_bp, url_prefix="/scorer")


if __name__ == "__main__":
    if os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
        DatabaseManager()
        init_ai()

    try:
        host_ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        host_ip = "127.0.0.1"

    port = int(os.environ.get("JUKEBOX_PORT", "5000"))
    print(f"\n=================================================")
    print(f" 🚀 JUKEBOX SERVER RUNNING")
    print(f"=================================================")
    print(f" ▶ PLAYER (Main):  http://{host_ip}:{port}")
    if HAS_DESKTOP:
        print(f" ▶ ADMIN (Tool):   http://{host_ip}:{port}/admin")
    if HAS_SCORER:
        print(f" ▶ SCORER (Web):   http://{host_ip}:{port}/scorer")
    print(f"=================================================\n")

    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
