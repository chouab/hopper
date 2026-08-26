"""
manager.py — cœur de gestion des processus (tunnels SSH, proxies SOCKS,
scripts...) déclarés dans config.json.

Chaque "item" est une ligne de commande shell rangée dans une "catégorie"
(rubrique) : tunnels, scripts, etc. Le manager sait :
  - démarrer / arrêter un item (avec tout son groupe de processus)
  - ajouter / supprimer des items et des catégories
  - persister l'état (config.json) et journaliser stdout/stderr par item
  - redémarrer automatiquement au boot les items marqués "autostart"
"""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("TUNNEL_MANAGER_CONFIG", BASE_DIR / "config.json"))
LOG_DIR = Path(os.environ.get("TUNNEL_MANAGER_LOG_DIR", BASE_DIR / "logs"))
LOG_DIR.mkdir(parents=True, exist_ok=True)

# Petit fichier annexe qui retient les pid en cours, pour pouvoir les
# retrouver au redémarrage du manager (le process reste vivant en arrière
# plan, seul le suivi en mémoire du manager disparaît).
RUNTIME_STATE_PATH = Path(os.environ.get("TUNNEL_MANAGER_RUNTIME_STATE", LOG_DIR / "running_pids.json"))

DEFAULT_CONFIG = {
    "categories": {
        "1. Tunnels": [],
        "2. Montages": [],
        "3. Scripts": [],
    }
}


def _new_id() -> str:
    return uuid.uuid4().hex[:8]


class TunnelManager:
    def __init__(self, config_path: Path = CONFIG_PATH):
        self.config_path = Path(config_path)
        self._lock = threading.RLock()
        self._procs: dict[str, subprocess.Popen] = {}
        # pid de processus démarrés par une instance précédente du manager et
        # retrouvés vivants au démarrage (voir _reconcile_running_pids) : on
        # n'a pas leur objet Popen, juste le pid, mais ça suffit pour vérifier
        # qu'ils tournent encore et pour les arrêter.
        self._external_pids: dict[str, int] = {}
        self._started_at: dict[str, float] = {}
        self._last_exit: dict[str, Optional[int]] = {}
        self._config = self._load_config()
        self._reconcile_running_pids()

    # ------------------------------------------------------------------ #
    # Config persistence
    # ------------------------------------------------------------------ #
    def _load_config(self) -> dict:
        if not self.config_path.exists():
            self.config_path.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False))
            return json.loads(json.dumps(DEFAULT_CONFIG))
        with open(self.config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("categories", {})
        return data

    def _save_config(self) -> None:
        tmp = self.config_path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._config, f, indent=2, ensure_ascii=False)
        tmp.replace(self.config_path)

    # ------------------------------------------------------------------ #
    # Lookup helpers
    # ------------------------------------------------------------------ #
    def _find_item(self, item_id: str):
        with self._lock:
            for cat_name, items in self._config["categories"].items():
                for item in items:
                    if item["id"] == item_id:
                        return cat_name, item
        return None, None

    def _is_alive(self, item_id: str) -> bool:
        proc = self._procs.get(item_id)
        if proc is not None:
            if proc.poll() is None:
                return True
            # process just died: record exit code and clean up
            self._last_exit[item_id] = proc.returncode
            self._procs.pop(item_id, None)
            self._write_runtime_state()
            return False

        pid = self._external_pids.get(item_id)
        if pid is not None:
            if self._pid_alive(pid):
                return True
            self._external_pids.pop(item_id, None)
            self._last_exit[item_id] = None  # code inconnu : process d'une session précédente
            self._write_runtime_state()
        return False

    # ------------------------------------------------------------------ #
    # Persistance des pid en cours (survit au redémarrage du manager)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _pid_alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True  # existe, appartient à un autre utilisateur
        return True

    @staticmethod
    def _pid_matches_command(pid: int, command: str) -> bool:
        # best-effort : évite d'adopter un pid réutilisé par un process sans rapport
        cmdline_path = Path(f"/proc/{pid}/cmdline")
        if not cmdline_path.exists():
            return True
        try:
            raw = cmdline_path.read_bytes()
        except OSError:
            return True
        cmdline = raw.replace(b"\x00", b" ").decode("utf-8", "replace")
        return command.strip() in cmdline

    def _reconcile_running_pids(self) -> None:
        data = {}
        if RUNTIME_STATE_PATH.exists():
            try:
                data = json.loads(RUNTIME_STATE_PATH.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                data = {}
        items_by_id = {
            item["id"]: item
            for items in self._config["categories"].values()
            for item in items
        }
        alive = {}
        for item_id, pid in data.items():
            item = items_by_id.get(item_id)
            if item is None:
                continue
            if self._pid_alive(pid) and self._pid_matches_command(pid, item["command"]):
                alive[item_id] = pid
        self._external_pids = alive
        self._write_runtime_state()

    def _write_runtime_state(self) -> None:
        merged = dict(self._external_pids)
        for item_id, proc in self._procs.items():
            if proc.poll() is None:
                merged[item_id] = proc.pid
        tmp = RUNTIME_STATE_PATH.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(merged, f)
        tmp.replace(RUNTIME_STATE_PATH)

    # ------------------------------------------------------------------ #
    # Public: read state
    # ------------------------------------------------------------------ #
    def get_state(self) -> dict:
        with self._lock:
            out = {"categories": {}}
            for cat_name, items in self._config["categories"].items():
                out_items = []
                for item in items:
                    alive = self._is_alive(item["id"])
                    pid = None
                    if alive:
                        proc = self._procs.get(item["id"])
                        pid = proc.pid if proc is not None else self._external_pids.get(item["id"])
                    out_items.append(
                        {
                            **item,
                            "running": alive,
                            "pid": pid,
                            "started_at": self._started_at.get(item["id"]) if alive else None,
                            "last_exit_code": self._last_exit.get(item["id"]),
                        }
                    )
                out["categories"][cat_name] = out_items
            return out

    def get_logs(self, item_id: str, n_lines: int = 200) -> str:
        log_path = LOG_DIR / f"{item_id}.log"
        if not log_path.exists():
            return ""
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return "".join(lines[-n_lines:])

    # ------------------------------------------------------------------ #
    # Public: mutate categories / items
    # ------------------------------------------------------------------ #
    def add_category(self, name: str) -> None:
        name = name.strip()
        if not name:
            raise ValueError("Nom de catégorie vide")
        with self._lock:
            self._config["categories"].setdefault(name, [])
            self._save_config()

    def remove_category(self, name: str) -> None:
        with self._lock:
            items = self._config["categories"].get(name, [])
            for item in list(items):
                self.stop(item["id"])
            self._config["categories"].pop(name, None)
            self._save_config()

    def add_item(self, category: str, name: str, command: str, autostart: bool = False) -> dict:
        if not name.strip() or not command.strip():
            raise ValueError("Nom et commande requis")
        with self._lock:
            self._config["categories"].setdefault(category, [])
            item = {
                "id": _new_id(),
                "name": name.strip(),
                "command": command.strip(),
                "autostart": bool(autostart),
            }
            self._config["categories"][category].append(item)
            self._save_config()
            return item

    def update_item(self, item_id: str, **fields) -> dict:
        with self._lock:
            _, item = self._find_item(item_id)
            if item is None:
                raise KeyError(item_id)
            for key in ("name", "command", "autostart"):
                if key in fields and fields[key] is not None:
                    item[key] = fields[key]
            self._save_config()
            return item

    def remove_item(self, item_id: str) -> None:
        with self._lock:
            self.stop(item_id)
            for items in self._config["categories"].values():
                for item in list(items):
                    if item["id"] == item_id:
                        items.remove(item)
            self._save_config()

    # ------------------------------------------------------------------ #
    # Public: start / stop
    # ------------------------------------------------------------------ #
    def start(self, item_id: str) -> dict:
        with self._lock:
            _, item = self._find_item(item_id)
            if item is None:
                raise KeyError(item_id)
            if self._is_alive(item_id):
                return {"ok": True, "already_running": True}

            log_path = LOG_DIR / f"{item_id}.log"
            log_f = open(log_path, "w", buffering=1, encoding="utf-8")
            log_f.write(f"--- start {time.strftime('%Y-%m-%d %H:%M:%S')} : {item['command']}\n")

            # shell=True pour accepter des commandes complexes (pipes, options...)
            # preexec_fn=os.setsid isole le process (et ses enfants, ex: ssh)
            # dans son propre groupe -> on peut tout tuer proprement avec killpg.
            proc = subprocess.Popen(
                item["command"],
                shell=True,
                stdout=log_f,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                preexec_fn=os.setsid,
                close_fds=True,
            )
            self._procs[item_id] = proc
            self._external_pids.pop(item_id, None)
            self._started_at[item_id] = time.time()
            self._last_exit[item_id] = None
            self._write_runtime_state()
            return {"ok": True, "pid": proc.pid}

    def stop(self, item_id: str, timeout: float = 5.0) -> dict:
        with self._lock:
            if not self._is_alive(item_id):
                self._procs.pop(item_id, None)
                self._external_pids.pop(item_id, None)
                return {"ok": True, "already_stopped": True}
            proc = self._procs.get(item_id)
            pid = proc.pid if proc is not None else self._external_pids[item_id]
            try:
                pgid = os.getpgid(pid)
                os.killpg(pgid, signal.SIGTERM)
            except ProcessLookupError:
                self._procs.pop(item_id, None)
                self._external_pids.pop(item_id, None)
                self._write_runtime_state()
                return {"ok": True}

        # attendre en dehors du lock pour ne pas bloquer le reste de l'app
        deadline = time.time() + timeout
        while time.time() < deadline:
            still_alive = proc.poll() is None if proc is not None else self._pid_alive(pid)
            if not still_alive:
                break
            time.sleep(0.2)
        else:
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass

        with self._lock:
            if proc is not None:
                self._last_exit[item_id] = proc.wait()
            else:
                self._last_exit[item_id] = None  # code inconnu : process adopté au démarrage
            self._procs.pop(item_id, None)
            self._external_pids.pop(item_id, None)
            self._write_runtime_state()
        return {"ok": True}

    # ------------------------------------------------------------------ #
    # Boot
    # ------------------------------------------------------------------ #
    def restore_autostart(self) -> None:
        with self._lock:
            all_items = [
                item for items in self._config["categories"].values() for item in items
            ]
        for item in all_items:
            if item.get("autostart"):
                try:
                    self.start(item["id"])
                except Exception:
                    pass

    def shutdown(self) -> None:
        with self._lock:
            ids = list(self._procs.keys())
        for item_id in ids:
            self.stop(item_id)
