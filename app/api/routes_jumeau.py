"""JUMEAU NUMÉRIQUE PRÉDICTIF : les 4 bases répondent ensemble à « que va-t-il se passer ? ».

  1. Redis      -> état ACTUEL de chaque station (vélos présents, capacité, position)
  2. Cassandra  -> PROFIL HORAIRE appris sur l'historique (départs / arrivées moyens par heure)
  3. Python     -> simulation heure par heure : stock futur = stock + arrivées - départs
  4. Neo4j      -> choix des stations donneuses : proches (point.distance) ET là où les vélos
                   de la station en manque sont partis (relation FLUX) -> on les ramène à contre-flux
  5. MongoDB    -> le plan de rééquilibrage est enregistré, puis exécuté et historisé
  6. Redis      -> stations « bonus » : un usager qui y rend son vélo gagne des points éco

Le résultat de Cassandra est mis en CACHE dans Redis 5 minutes (motif cache-aside).
"""
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from cassandra.concurrent import execute_concurrent_with_args
from fastapi import APIRouter, HTTPException

from api.outils import distance_km
from db import get_cassandra, get_mongo, get_redis, neo4j_query

router = APIRouter(prefix="/api/jumeau", tags=["Jumeau prédictif (4 bases)"])

CAPACITE_CAMION = 20          # vélos transportés par arrêt
DISTANCE_MAX_M = 4000         # un donneur doit être à moins de 4 km
TTL_CACHE = 300               # cache Redis du profil Cassandra (secondes)
TTL_BONUS = 1800              # durée de vie des stations bonus (secondes)
POINTS_BONUS = 10


def chrono(timings, nom, fonction):
    """Exécute fonction() et note sa durée en ms dans timings[nom]."""
    t0 = time.perf_counter()
    resultat = fonction()
    timings[nom] = round((time.perf_counter() - t0) * 1000, 1)
    return resultat


# --------------------------------------------------------------------- 1. Redis : état actuel
def etat_actuel():
    r = get_redis()
    pipe = r.pipeline()
    for sid in r.zrange("stations:geo", 0, -1):
        pipe.hgetall(f"station:{sid}")
    return {int(s["id"]): s for s in pipe.execute() if s}#a3tina le stock actuel, la capacité, les places libres et les coordonnées.


# --------------------------------------------------------------------- 2. Cassandra : profil horaire
def profil_horaire(ids, jour_type, heures):
    """Moyenne de départs et d'arrivées par station et par heure.
    Cache-aside : on regarde d'abord Redis ; sinon on lit Cassandra et on met en cache."""
    r = get_redis()
    cle = f"cache:profil:{jour_type}:{'-'.join(map(str, heures))}"
    en_cache = r.get(cle)
    if en_cache:
        return {int(k): v for k, v in json.loads(en_cache).items()}, True

    s = get_cassandra()
    nb_jours = s.execute("SELECT valeur FROM velos.meta WHERE cle = %s", (f"jours_{jour_type}",)).one()
    nb_jours = int(nb_jours.valeur) if nb_jours else 1
    stmt = s.prepare("""SELECT heure, departs, arrivees FROM velos.profil_station_heure
                        WHERE station_id = ? AND jour_type = ? AND heure IN ?""")
    resultats = execute_concurrent_with_args(s, stmt, [(i, jour_type, heures) for i in ids], concurrency=64)
    profil = {}
    for sid, (ok, rows) in zip(ids, resultats):
        par_heure = {h: {"dep": 0.0, "arr": 0.0} for h in heures}
        if ok:
            for row in rows:
                par_heure[row.heure] = {"dep": (row.departs or 0) / nb_jours, "arr": (row.arrivees or 0) / nb_jours}
        profil[sid] = [par_heure[h] for h in heures]
    r.set(cle, json.dumps(profil), ex=TTL_CACHE)
    return profil, False


# --------------------------------------------------------------------- 3. simulation
def simuler(station, profil_station, heures):
    """Stock prévu heure par heure. Renvoie la courbe, l'heure où la station sera vide / pleine,
    les emprunts impossibles (demande non servie) et les retours impossibles (station pleine)."""
    cap = int(station["capacite"])
    stock = float(station["velos_dispo"])
    courbe = [round(stock, 1)]
    vide_dans = pleine_dans = None
    non_servis = refuses = 0.0
    for k, p in enumerate(profil_station):
        net = p["arr"] - p["dep"]
        apres = stock + net
        if apres < 0:
            if vide_dans is None:                       # interpolation dans l'heure
                vide_dans = k + (stock / -net if net else 0)
            non_servis += -apres
            apres = 0.0
        elif apres > cap:
            if pleine_dans is None:
                pleine_dans = k + ((cap - stock) / net if net else 0)
            refuses += apres - cap
            apres = float(cap)
        stock = apres
        courbe.append(round(stock, 1))
    if vide_dans is None and float(station["velos_dispo"]) == 0:
        vide_dans = 0.0
    if pleine_dans is None and int(station["places_libres"]) == 0:
        pleine_dans = 0.0
    risque = "vide" if vide_dans is not None else "pleine" if pleine_dans is not None else "ok"
    return {
        "id": int(station["id"]), "nom": station["nom"], "zone": station["zone"],
        "lat": float(station["lat"]), "lon": float(station["lon"]), "capacite": cap,
        "stock_actuel": int(station["velos_dispo"]), "courbe": courbe,
        "heures": [f"{h}h" for h in heures] + [f"{(heures[-1] + 1) % 24}h"],
        "risque": risque,
        "vide_dans_h": None if vide_dans is None else round(vide_dans, 2),
        "pleine_dans_h": None if pleine_dans is None else round(pleine_dans, 2),
        "emprunts_impossibles": round(non_servis, 1),
        "retours_impossibles": round(refuses, 1),
    }


def heure_locale():
    maintenant = datetime.now(ZoneInfo("Africa/Tunis"))
    return ("weekend" if maintenant.weekday() >= 5 else "semaine"), maintenant.hour


@router.get("/prevision")
def prevision(horizon: int = 3, jour_type: str = "", heure: int = -1):
    """Prévoit l'état de chaque station sur les `horizon` prochaines heures."""
    if not 1 <= horizon <= 6:
        raise HTTPException(422, "horizon entre 1 et 6 heures")
    jt, h = heure_locale()
    jour_type = jour_type or jt
    heure = h if heure < 0 else heure % 24
    heures = [(heure + k) % 24 for k in range(horizon)]

    timings = {}
    stations = chrono(timings, "redis_etat_ms", etat_actuel)
    profil, cache = chrono(timings, "cassandra_profil_ms", lambda: profil_horaire(list(stations), jour_type, heures))
    previsions = chrono(timings, "simulation_ms",
                        lambda: [simuler(stations[i], profil[i], heures) for i in stations if i in profil])

    # Stations bonus (Redis, TTL) : celles qui vont se vider -> rendre son vélo là rapporte des points
    a_vider = sorted([p for p in previsions if p["risque"] == "vide"],
                     key=lambda p: (p["vide_dans_h"], -p["emprunts_impossibles"]))
    bonus = [p["id"] for p in a_vider[:15]]
    r = get_redis()
    pipe = r.pipeline()
    pipe.delete("stations:bonus")
    if bonus:
        pipe.sadd("stations:bonus", *bonus)
        pipe.expire("stations:bonus", TTL_BONUS)
    pipe.execute()

    return {
        "jour_type": jour_type, "heure": heure, "horizon": horizon,
        "profil_depuis_cache": cache, "timings": timings,
        "resume": {
            "stations_vont_se_vider": sum(p["risque"] == "vide" for p in previsions),
            "stations_vont_se_remplir": sum(p["risque"] == "pleine" for p in previsions),
            "emprunts_impossibles": round(sum(p["emprunts_impossibles"] for p in previsions)),
            "retours_impossibles": round(sum(p["retours_impossibles"] for p in previsions)),
        },
        "stations_bonus": bonus,
        "stations": previsions,
    }


# --------------------------------------------------------------------- 4. Neo4j : appariement
def candidats_neo4j(receveurs, donneurs):
    """Pour chaque couple (station en manque, station en surplus) à moins de 4 km :
    distance réelle + nombre de trajets historiques receveur -> donneur (FLUX).
    Un FLUX élevé = les vélos de la station en manque sont partis LÀ : on les ramène."""
    paires = [{"r": r["id"], "d": d["id"]} for r in receveurs for d in donneurs]
    return neo4j_query("""
        UNWIND $paires AS p
        MATCH (v:Station {id: p.r}), (d:Station {id: p.d})
        WITH v, d, point.distance(v.position, d.position) AS dist
        WHERE dist <= $dmax
        OPTIONAL MATCH (v)-[f:FLUX]->(d)
        RETURN v.id AS receveur, d.id AS donneur, toInteger(dist) AS distance_m,
               coalesce(f.nb_trajets, 0) AS flux""", paires=paires, dmax=DISTANCE_MAX_M)


def candidats_sans_neo4j(receveurs, donneurs):
    res = []
    for r in receveurs:
        for d in donneurs:
            dist = distance_km(r["lat"], r["lon"], d["lat"], d["lon"]) * 1000
            if dist <= DISTANCE_MAX_M:
                res.append({"receveur": r["id"], "donneur": d["id"], "distance_m": int(dist), "flux": 0})
    return res


@router.post("/plan")
def creer_plan(horizon: int = 3, jour_type: str = "", heure: int = -1):
    """Calcule la tournée du camion de rééquilibrage et l'enregistre dans MongoDB."""
    prev = prevision(horizon, jour_type, heure)
    timings = dict(prev["timings"])
    par_id = {p["id"]: p for p in prev["stations"]}

    # Besoins (stations qui vont se vider) et surplus (stations qui vont déborder)
    receveurs = [dict(p, besoin=min(round(p["emprunts_impossibles"]) + 2, p["capacite"] - p["stock_actuel"]))
                 for p in prev["stations"] if p["risque"] == "vide"]
    donneurs = [dict(p, surplus=min(round(p["retours_impossibles"]) + 2, p["stock_actuel"]))
                for p in prev["stations"] if p["risque"] == "pleine"]
    receveurs = [r for r in receveurs if r["besoin"] > 0]
    donneurs = [d for d in donneurs if d["surplus"] > 0]

    source = "neo4j"
    try:
        cands = chrono(timings, "neo4j_appariement_ms", lambda: candidats_neo4j(receveurs, donneurs))
    except Exception:  # noqa: BLE001
        source = "distance seule (Neo4j indisponible)"
        cands = candidats_sans_neo4j(receveurs, donneurs)

    # Appariement glouton : la station la plus urgente choisit d'abord son donneur.
    # Coût = distance divisée par (1 + flux/50) : un donneur « naturel » paraît plus proche.
    surplus = {d["id"]: d["surplus"] for d in donneurs}
    par_receveur = {}
    for c in cands:
        c["cout"] = c["distance_m"] / (1 + c["flux"] / 50)
        par_receveur.setdefault(c["receveur"], []).append(c)
    transferts = []
    for rcv in sorted(receveurs, key=lambda x: (x["vide_dans_h"], -x["besoin"])):
        besoin = rcv["besoin"]
        for c in sorted(par_receveur.get(rcv["id"], []), key=lambda c: c["cout"]):
            if besoin <= 0:
                break
            n = min(besoin, surplus[c["donneur"]], CAPACITE_CAMION)
            if n <= 0:
                continue
            surplus[c["donneur"]] -= n
            besoin -= n
            transferts.append({"donneur": c["donneur"], "receveur": rcv["id"], "velos": n,
                               "distance_m": c["distance_m"], "flux_historique": c["flux"]})

    # Ordre de la tournée : plus proche voisin (on enchaîne le transfert dont le donneur est le plus près)
    tournee, restant, pos, total_km = [], transferts[:], None, 0.0
    while restant:
        if pos is None:
            suivant = restant[0]
        else:
            suivant = min(restant, key=lambda t: distance_km(pos[0], pos[1], par_id[t["donneur"]]["lat"],
                                                             par_id[t["donneur"]]["lon"]))
        restant.remove(suivant)
        d, rcv = par_id[suivant["donneur"]], par_id[suivant["receveur"]]
        approche = 0.0 if pos is None else distance_km(pos[0], pos[1], d["lat"], d["lon"])
        total_km += approche + suivant["distance_m"] / 1000
        tournee.append({**suivant, "ordre": len(tournee) + 1,
                        "donneur_nom": d["nom"], "receveur_nom": rcv["nom"],
                        "donneur_pos": [d["lat"], d["lon"]], "receveur_pos": [rcv["lat"], rcv["lon"]],
                        "vide_dans_h": rcv["vide_dans_h"]})
        pos = (rcv["lat"], rcv["lon"])

    plan = {
        "_id": f"PLAN-{datetime.now():%Y%m%d-%H%M%S}",
        "cree_le": datetime.now().replace(microsecond=0),
        "jour_type": prev["jour_type"], "heure": prev["heure"], "horizon": prev["horizon"],
        "appariement": source, "statut": "propose",
        "velos_a_deplacer": sum(t["velos"] for t in tournee),
        "distance_totale_km": round(total_km, 2),
        "stations_secourues": len({t["receveur"] for t in tournee}),
        "etapes": tournee,
    }
    chrono(timings, "mongo_enregistrement_ms", lambda: get_mongo().plans_reequilibrage.insert_one(plan))
    plan["timings"] = timings
    return plan


@router.get("/plans")
def historique_plans(limite: int = 10):
    return list(get_mongo().plans_reequilibrage.find({}, {"etapes": 0}).sort("cree_le", -1).limit(limite))


# --------------------------------------------------------------------- 5. exécution du plan
@router.post("/plan/{plan_id}/executer")
def executer_plan(plan_id: str):
    """Le camion passe : les vélos changent de station dans Redis, MongoDB, Cassandra et Neo4j."""
    from api.routes_flux import inserer_releve, journal   # import local : évite un import circulaire

    db, r = get_mongo(), get_redis()
    plan = db.plans_reequilibrage.find_one({"_id": plan_id})
    if not plan:
        raise HTTPException(404, "Plan introuvable")
    if plan["statut"] != "propose":
        raise HTTPException(409, f"Plan déjà {plan['statut']}")

    deplaces, avert, maintenant = 0, [], datetime.now().replace(microsecond=0)
    for e in plan["etapes"]:
        d, v = e["donneur"], e["receveur"]
        places = int(r.hget(f"station:{v}", "places_libres") or 0)
        n = min(e["velos"], places, r.scard(f"station:{d}:velos"))
        if n <= 0:
            continue
        velos = r.spop(f"station:{d}:velos", n)                    # Redis : on charge le camion
        pipe = r.pipeline()
        pipe.sadd(f"station:{v}:velos", *velos)                    # ... et on décharge
        pipe.hincrby(f"station:{d}", "velos_dispo", -len(velos))
        pipe.hincrby(f"station:{d}", "places_libres", len(velos))
        pipe.hincrby(f"station:{v}", "velos_dispo", len(velos))
        pipe.hincrby(f"station:{v}", "places_libres", -len(velos))
        for vid in velos:
            pipe.hset(f"velo:{vid}", "station", v)
        pipe.execute()
        ids = [int(x) for x in velos]
        db.velos.update_many({"_id": {"$in": ids}}, {"$set": {"station_actuelle": v}})   # MongoDB
        lat, lon = e["receveur_pos"]
        try:                                                        # Cassandra : trace de chaque vélo
            for vid in ids:
                inserer_releve(vid, maintenant, lat, lon, None, "reequilibrage", None)
        except Exception as ex:  # noqa: BLE001
            avert.append(f"Cassandra non mis à jour : {ex.__class__.__name__}")
        try:                                                        # Neo4j : relation REEQUILIBRAGE
            neo4j_query("""MATCH (a:Station {id: $d}), (b:Station {id: $v})
                MERGE (a)-[x:REEQUILIBRAGE]->(b)
                ON CREATE SET x.nb_velos = $n, x.nb_passages = 1
                ON MATCH SET x.nb_velos = x.nb_velos + $n, x.nb_passages = x.nb_passages + 1""",
                        d=d, v=v, n=len(ids))
        except Exception as ex:  # noqa: BLE001
            avert.append(f"Neo4j non mis à jour : {ex.__class__.__name__}")
        deplaces += len(ids)

    db.plans_reequilibrage.update_one({"_id": plan_id}, {"$set": {
        "statut": "execute", "execute_le": maintenant, "velos_deplaces": deplaces}})
    journal({"type": "camion", "texte": f"Plan {plan_id} exécuté : {deplaces} vélos déplacés"})
    return {"plan_id": plan_id, "velos_deplaces": deplaces, "avertissements": sorted(set(avert))}


# --------------------------------------------------------------------- 6. classement éco
@router.get("/eco")
def classement_eco(n: int = 10):
    r = get_redis()
    top = r.zrevrange("classement:eco", 0, n - 1, withscores=True)
    bonus = sorted(int(x) for x in r.smembers("stations:bonus"))
    pipe = r.pipeline()
    for sid in bonus:
        pipe.hget(f"station:{sid}", "nom")
    noms = pipe.execute()
    return {"classement": [{"user_id": u, "points": int(p)} for u, p in top],
            "stations_bonus": [{"id": i, "nom": nm} for i, nm in zip(bonus, noms)],
            "expire_dans_sec": r.ttl("stations:bonus")}
