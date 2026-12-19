"""Fonctions métier communes (tarif, distance)."""
from math import asin, cos, radians, sin, sqrt


def distance_km(lat1, lon1, lat2, lon2):
    """Distance à vol d'oiseau (formule de haversine)."""
    lat1, lon1, lat2, lon2 = map(radians, map(float, (lat1, lon1, lat2, lon2)))
    a = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return round(2 * 6371 * asin(sqrt(a)), 3)


def calculer_cout(duree_sec, type_abonnement, type_velo, tarif_reduit):
    """Même tarif que dans les données (voir LISEZMOI_donnees.md).
    Abonné : 45 min incluses puis 0,15 $/min. Occasionnel : 2 $ + 0,15 $/min après 30 min.
    Électrique : +0,10 $/min. Tarif réduit : -50 %. Plafond 25 $."""
    minutes = duree_sec / 60
    if type_abonnement == "abonne":
        cout = max(0, minutes - 45) * 0.15
    else:
        cout = 2 + max(0, minutes - 30) * 0.15
    if type_velo == "electrique":
        cout += minutes * 0.10
    if tarif_reduit:
        cout *= 0.5
    return round(min(cout, 25), 2)
