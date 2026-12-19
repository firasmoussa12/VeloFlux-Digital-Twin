"""Point d'entrée de l'API. Documentation interactive : http://localhost:8000/docs"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api import (routes_benchmark, routes_cassandra, routes_flux, routes_jumeau, routes_mongo,
                 routes_neo4j, routes_powerbi, routes_redis)
from db import get_cassandra, get_mongo, get_redis, neo4j_query

STATIC = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="VéloFlux - gestion des vélos en libre-service",
              description="MongoDB (référence) · Cassandra (historique) · Redis (temps réel) · Neo4j (graphe)")

for module in (routes_mongo, routes_cassandra, routes_redis, routes_neo4j, routes_flux, routes_jumeau,
               routes_powerbi, routes_benchmark):
    app.include_router(module.router)


@app.get("/api/sante", tags=["Système"])
def sante():
    """Vérifie que les 4 bases répondent."""
    etat = {}
    for nom, test in {
        "mongodb": lambda: get_mongo().command("ping"),
        "redis": lambda: get_redis().ping(),
        "cassandra": lambda: get_cassandra().execute("SELECT release_version FROM system.local").one(),
        "neo4j": lambda: neo4j_query("RETURN 1 AS ok"),
    }.items():
        try:
            test()
            etat[nom] = "ok"
        except Exception as e:  # noqa: BLE001
            etat[nom] = f"erreur : {e.__class__.__name__}"
    return etat


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def accueil():
    return FileResponse(STATIC / "index.html")
