"""
app.py — serveur Flask exposant une API + une UI web pour piloter
TunnelManager (tunnels SSH, proxies SOCKS, scripts, etc.).

Lancement en dev :
    python3 app.py

En prod : voir tunnel-manager.service (systemd) fourni à côté.
"""

import atexit
import os

from flask import Flask, jsonify, render_template, request

from manager import TunnelManager

app = Flask(__name__)
manager = TunnelManager()

HOST = os.environ.get("TUNNEL_MANAGER_HOST", "127.0.0.1")
PORT = int(os.environ.get("TUNNEL_MANAGER_PORT", "8765"))


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/state")
def api_state():
    return jsonify(manager.get_state())


@app.route("/api/categories", methods=["POST"])
def api_add_category():
    data = request.get_json(force=True) or {}
    try:
        manager.add_category(data.get("name", ""))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(manager.get_state())


@app.route("/api/categories/<category>", methods=["DELETE"])
def api_remove_category(category):
    manager.remove_category(category)
    return jsonify(manager.get_state())


@app.route("/api/categories/<category>/items", methods=["POST"])
def api_add_item(category):
    data = request.get_json(force=True) or {}
    try:
        manager.add_item(
            category,
            data.get("name", ""),
            data.get("command", ""),
            bool(data.get("autostart", False)),
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(manager.get_state())


@app.route("/api/items/<item_id>", methods=["PATCH"])
def api_update_item(item_id):
    data = request.get_json(force=True) or {}
    try:
        manager.update_item(
            item_id,
            name=data.get("name"),
            command=data.get("command"),
            autostart=data.get("autostart"),
        )
    except KeyError:
        return jsonify({"error": "item introuvable"}), 404
    return jsonify(manager.get_state())


@app.route("/api/items/<item_id>", methods=["DELETE"])
def api_remove_item(item_id):
    manager.remove_item(item_id)
    return jsonify(manager.get_state())


@app.route("/api/items/<item_id>/start", methods=["POST"])
def api_start_item(item_id):
    try:
        result = manager.start(item_id)
    except KeyError:
        return jsonify({"error": "item introuvable"}), 404
    return jsonify({**result, "state": manager.get_state()})


@app.route("/api/items/<item_id>/stop", methods=["POST"])
def api_stop_item(item_id):
    result = manager.stop(item_id)
    return jsonify({**result, "state": manager.get_state()})


@app.route("/api/items/<item_id>/logs")
def api_item_logs(item_id):
    n = int(request.args.get("n", "200"))
    return jsonify({"logs": manager.get_logs(item_id, n)})


def _on_exit():
    # Ne coupe PAS les tunnels en cours à l'arrêt du serveur web : on veut
    # pouvoir redémarrer l'UI sans interrompre les connexions actives.
    pass


atexit.register(_on_exit)

if __name__ == "__main__":
    manager.restore_autostart()
    app.run(host=HOST, port=PORT, debug=False)
