# Tunnel Manager

Petit service Python (Flask) avec interface web pour activer/arrêter des
lignes de commande arbitraires (tunnels SSH, proxies SOCKS, scripts...),
rangées par rubriques configurables (onglets).

## Fonctionnalités

- Rubriques dynamiques ("tunnels", "scripts", ou toute autre catégorie créée
  depuis l'UI) affichées sous forme d'onglets.
- Ajout / suppression de commandes directement depuis l'interface, dans
  n'importe quelle rubrique.
- Activer / arrêter chaque commande d'un clic ; statut (en cours / arrêté,
  PID, code de sortie) mis à jour toutes les 4 secondes.
- Logs (stdout/stderr) consultables par commande depuis l'UI.
- Option "démarrage auto" par commande : relancée automatiquement quand le
  service démarre (utile après un reboot du serveur).
- Arrêt propre : chaque commande tourne dans son propre groupe de process
  (utile pour `ssh`, qui peut créer des enfants) et est stoppée avec
  SIGTERM puis SIGKILL si besoin.
- Toute la config vit dans un simple fichier `config.json` (pas de YAML),
  éditable à la main ou entièrement via l'UI.

## Installation (Ubuntu, comme service systemd)

```bash
# depuis le dossier tunnel-manager/
sudo ./install.sh
```

Par défaut le service tourne sous ton propre compte utilisateur (celui qui a
lancé `sudo`), ce qui est important : c'est ce compte qui doit avoir accès à
tes clés SSH / `~/.ssh/config` / agent SSH pour que les tunnels fonctionnent.
Pour installer sous un autre compte : `sudo ./install.sh un_autre_user`.

L'installeur :
- copie les fichiers dans `/opt/tunnel-manager`
- crée un virtualenv et installe Flask
- crée `config.json` (à partir de `config.example.json` si absent)
- installe et démarre le service systemd `tunnel-manager`

## Utilisation

- Interface web : http://127.0.0.1:8765 (écoute en local par défaut, pas
  d'authentification — voir "Sécurité" ci-dessous).
- Statut / logs du service :
  ```bash
  systemctl status tunnel-manager
  journalctl -u tunnel-manager -f
  ```
- Redémarrer après modif manuelle de `config.json` :
  ```bash
  sudo systemctl restart tunnel-manager
  ```

## Accéder à l'UI depuis un autre poste

Le service écoute sur `127.0.0.1` par défaut (pas exposé sur le réseau).
Deux options :

1. Ouvrir un tunnel SSH vers le serveur qui héberge Tunnel Manager :
   ```bash
   ssh -L 8765:127.0.0.1:8765 user@ce-serveur
   ```
   puis ouvrir http://127.0.0.1:8765 sur ton poste.

2. Changer `TUNNEL_MANAGER_HOST` dans `tunnel-manager.service` (ex: `0.0.0.0`
   pour écouter sur toutes les interfaces) — dans ce cas, mets en place une
   authentification devant (reverse proxy nginx + basic auth, par exemple),
   l'UI elle-même n'en a pas.

## Format de config.json

```json
{
  "categories": {
    "tunnels": [
      {
        "id": "a1b2c3d4",
        "name": "SOCKS proxy - bastion prod",
        "command": "ssh -N -D 1080 user@bastion.example.com",
        "autostart": false
      }
    ],
    "scripts": []
  }
}
```

- Les clés de `categories` sont les onglets affichés dans l'UI.
- `command` est exécutée telle quelle via un shell (`shell=True`), donc les
  pipes, variables d'environnement, etc. fonctionnent.
- `autostart: true` relance automatiquement la commande au démarrage du
  service.

## Développement / test en local (sans systemd)

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp config.example.json config.json
python3 app.py
```

Puis ouvrir http://127.0.0.1:8765.

## Sécurité

- Toute commande ajoutée dans l'UI est exécutée avec les droits de
  l'utilisateur système du service (voir `User=` dans le fichier systemd).
  N'expose pas l'UI sur un réseau non fiable sans authentification devant
  (nginx + basic auth, ou VPN/tunnel SSH comme ci-dessus) : quiconque y a
  accès peut exécuter n'importe quelle commande shell sur la machine.
- Les logs de chaque commande sont stockés dans `logs/<id>.log` sans
  rotation automatique — pense à les nettoyer périodiquement ou à ajouter
  une règle `logrotate` si tes tunnels tournent longtemps et sont verbeux.

## Désinstallation

```bash
sudo systemctl disable --now tunnel-manager
sudo rm /etc/systemd/system/tunnel-manager.service
sudo systemctl daemon-reload
sudo rm -rf /opt/tunnel-manager
```
