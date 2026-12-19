"""Charge les CSV dans les 4 bases. Usage : python -m load.load_all  (ou --force pour tout recharger)"""
import sys
import time

import config
from load import load_cassandra, load_mongo, load_neo4j, load_redis


def avec_reessai(nom, fonction, force, essais=10):
    """Les bases peuvent mettre du temps à accepter les connexions : on réessaie."""
    for i in range(1, essais + 1):
        try:
            return fonction(force=force)
        except Exception as e:  # noqa: BLE001
            if i == essais:
                raise
            print(f"{nom} pas encore prêt ({e.__class__.__name__}: {e}) - nouvel essai dans 10 s")
            time.sleep(10)


if __name__ == "__main__":
    force = config.FORCE_RELOAD or "--force" in sys.argv
    debut = time.time()
    avec_reessai("MongoDB", load_mongo.charger, force)
    avec_reessai("Redis", load_redis.charger, force)
    avec_reessai("Neo4j", load_neo4j.charger, force)
    avec_reessai("Cassandra", load_cassandra.charger, force)
    print(f"Chargement terminé en {time.time() - debut:.0f} s")
