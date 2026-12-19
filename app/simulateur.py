"""Simulateur : des usagers empruntent et rendent des vélos en continu en appelant l'API.
Il fait vivre le tableau de bord temps réel (Redis) et ajoute des trajets dans les autres bases.

Lancement : python simulateur.py          (variable API_URL, par défaut http://localhost:8000)
Arrêt (Docker) : docker compose stop simulateur
"""
import os
import random
import time

import requests

API = os.getenv("API_URL", "http://localhost:8000")
PAUSE = float(os.getenv("PAUSE_SEC", "1.5"))
NB_UTILISATEURS = 10434
TYPES_PANNE = ["frein", "pneu", "chaine", "selle", "eclairage", "derailleur"]


def attendre_api():
    while True:
        try:
            if requests.get(f"{API}/api/sante", timeout=5).ok:
                return
        except requests.RequestException:
            pass
        print("En attente de l'API...")
        time.sleep(5)


def main():
    attendre_api()
    stations = [s for s in requests.get(f"{API}/api/redis/stations", timeout=30).json()]
    print(f"Simulateur démarré ({len(stations)} stations)")
    en_cours = {}   # user_id -> station de départ
    bonus, tour = set(), 0

    while True:
        try:
            # 0) toutes les ~90 s : prévision du jumeau -> met à jour les stations bonus (Redis)
            if tour % 60 == 0:
                prev = requests.get(f"{API}/api/jumeau/prevision", timeout=60)
                if prev.ok:
                    bonus = set(prev.json()["stations_bonus"])
            tour += 1

            # 1) un nouvel emprunt
            user = f"U{random.randint(1, NB_UTILISATEURS):05d}"
            if user not in en_cours:
                st = random.choice(stations)
                rep = requests.post(f"{API}/api/flux/emprunter",
                                    json={"user_id": user, "station_id": int(st["id"])}, timeout=10)
                if rep.ok:
                    en_cours[user] = st

            # 2) un retour, vers une station proche (moins de 2 km), si des trajets sont en cours
            if en_cours and random.random() < 0.8:
                user = random.choice(list(en_cours))
                dep = en_cours[user]
                proches = requests.get(f"{API}/api/redis/proches", timeout=10, params={
                    "lat": dep["lat"], "lon": dep["lon"], "rayon_m": 2000}).json()
                libres = [s for s in proches if int(s["places_libres"]) > 0] or proches
                # 40 % des usagers choisissent une station bonus proche si elle existe (incitation)
                bonus_proches = [s for s in libres if int(s["id"]) in bonus]
                arr = random.choice(bonus_proches if bonus_proches and random.random() < 0.4 else libres)
                duree = random.randint(180, 1800)   # entre 3 et 30 min
                rep = requests.post(f"{API}/api/flux/rendre", timeout=10, json={
                    "user_id": user, "station_id": int(arr["id"]), "duree_sec": duree})
                if rep.ok or rep.status_code == 404:
                    en_cours.pop(user, None)

            # 3) de temps en temps, une panne
            if random.random() < 0.03:
                st = random.choice(stations)
                velos = requests.get(f"{API}/api/redis/stations/{st['id']}", timeout=10).json().get("velos", [])
                if velos:
                    requests.post(f"{API}/api/flux/pannes", timeout=10, json={
                        "velo_id": int(random.choice(velos)), "station_id": int(st["id"]),
                        "type_panne": random.choice(TYPES_PANNE),
                        "gravite": random.choice(["mineure", "mineure", "majeure", "critique"])})
        except requests.RequestException as e:
            print("Erreur réseau :", e)
        time.sleep(PAUSE)


if __name__ == "__main__":
    main()
