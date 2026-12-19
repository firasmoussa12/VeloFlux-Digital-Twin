#!/bin/sh
# 1) Chargement des CSV dans les 4 bases (ignoré si déjà fait, sauf FORCE_RELOAD=1)
# 2) Démarrage de l'API + front sur le port 8000
set -e
python -m load.load_all
exec uvicorn api.main:app --host 0.0.0.0 --port 8000
