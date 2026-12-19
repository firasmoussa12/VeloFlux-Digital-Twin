"""Connexions aux 4 SGBD (une seule instance de chaque, créée à la première utilisation)."""
from functools import lru_cache

import redis
from cassandra.cluster import Cluster
from neo4j import GraphDatabase
from pymongo import MongoClient

import config


@lru_cache
def get_mongo():
    """Retourne la base MongoDB 'velos'."""
    return MongoClient(config.MONGO_URI)[config.MONGO_DB]


@lru_cache
def get_redis():
    """decode_responses=True : Redis renvoie des str au lieu de bytes."""
    return redis.Redis(host=config.REDIS_HOST, port=config.REDIS_PORT, decode_responses=True)


@lru_cache
def get_cassandra():
    """Session Cassandra (sans keyspace : les requêtes utilisent velos.table)."""
    kwargs = {}
    try:  # Python >= 3.12 n'a plus asyncore -> on utilise le réacteur asyncio du driver
        import asyncore  # noqa: F401
    except ImportError:
        from cassandra.io.asyncioreactor import AsyncioConnection
        kwargs["connection_class"] = AsyncioConnection
    cluster = Cluster(config.CASSANDRA_HOSTS, **kwargs)
    return cluster.connect()


@lru_cache
def get_neo4j():
    return GraphDatabase.driver(config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD))


def neo4j_query(cypher, **params):
    """Exécute une requête Cypher et renvoie une liste de dictionnaires."""
    records, _, _ = get_neo4j().execute_query(cypher, params, database_="neo4j")
    return [r.data() for r in records]
