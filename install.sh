#!/usr/bin/env bash
# Installe Tunnel Manager en tant que service systemd sur Ubuntu.
# Usage: sudo ./install.sh [utilisateur_qui_fait_tourner_le_service]
#
# Par défaut, le service tourne sous le compte qui lance ce script (via sudo),
# ce qui est important : c'est ce compte qui doit avoir la config SSH
# (~/.ssh/config, clés, agent...) utilisée par tes tunnels.

set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Lance ce script avec sudo." >&2
  exit 1
fi

TARGET_USER="${1:-${SUDO_USER:-$USER}}"
if [[ "$TARGET_USER" == "root" ]]; then
  echo "Attention : installation pour l'utilisateur root. C'est déconseillé pour des tunnels SSH persos." >&2
fi
TARGET_GROUP="$(id -gn "$TARGET_USER")"

INSTALL_DIR="/opt/tunnel-manager"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> Installation dans $INSTALL_DIR pour l'utilisateur $TARGET_USER"

mkdir -p "$INSTALL_DIR"
rsync -a --exclude 'venv' --exclude 'logs' --exclude '__pycache__' "$SRC_DIR"/ "$INSTALL_DIR"/

if [[ ! -f "$INSTALL_DIR/config.json" ]]; then
  cp "$INSTALL_DIR/config.example.json" "$INSTALL_DIR/config.json"
  echo "==> config.json créé à partir de config.example.json"
fi

mkdir -p "$INSTALL_DIR/logs"

if ! command -v python3 >/dev/null; then
  echo "python3 introuvable. Installe-le (apt install python3 python3-venv) puis relance." >&2
  exit 1
fi

python3 -m venv "$INSTALL_DIR/venv"
"$INSTALL_DIR/venv/bin/pip" install --upgrade pip -q
"$INSTALL_DIR/venv/bin/pip" install -r "$INSTALL_DIR/requirements.txt" -q

chown -R "$TARGET_USER:$TARGET_GROUP" "$INSTALL_DIR"

sed -e "s/__USER__/$TARGET_USER/" -e "s/__GROUP__/$TARGET_GROUP/" \
  "$INSTALL_DIR/tunnel-manager.service" > /etc/systemd/system/tunnel-manager.service

systemctl daemon-reload
systemctl enable tunnel-manager.service
systemctl restart tunnel-manager.service

echo "==> Terminé."
echo "    Statut : systemctl status tunnel-manager"
echo "    Logs   : journalctl -u tunnel-manager -f"
echo "    UI     : http://127.0.0.1:8765  (tunnel SSH depuis ton poste si besoin :"
echo "             ssh -L 8765:127.0.0.1:8765 $TARGET_USER@<cette-machine>)"
