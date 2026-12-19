"""Lecture des CSV de data/ avec les bons types (dates, entiers, booléens)."""
import pandas as pd

import config

# Colonnes à convertir en datetime pour chaque fichier
DATES = {
    "utilisateurs": ["date_inscription"],
    "velos": ["dernier_trajet"],
    "locations": ["debut", "fin"],
    "avis": ["date_avis"],
    "pannes": ["date_signalement", "date_resolution"],
    "releves": ["horodatage"],
}

# Colonnes entières qui contiennent des vides : pandas les lit en float (1987.0),
# on les convertit en entier "nullable" (Int64)
ENTIERS_AVEC_VIDES = {
    "utilisateurs": ["annee_naissance"],
    "velos": ["batterie_pct"],
    "releves": ["batterie_pct"],
}


def lire(nom):
    """Lit data/<nom>.csv et convertit les colonnes de dates."""
    df = pd.read_csv(config.DATA_DIR / f"{nom}.csv")
    for col in DATES.get(nom, []):
        df[col] = pd.to_datetime(df[col])
    for col in ENTIERS_AVEC_VIDES.get(nom, []):
        df[col] = df[col].astype("Int64")
    return df


def est_vide(v):
    """True si la valeur est absente (NaN, NaT, None)."""
    if v is None:
        return True
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def en_python(v):
    """Convertit les types pandas/numpy en types Python simples."""
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if hasattr(v, "item"):          # numpy int64 / float64 / bool_
        return v.item()
    return v


def lignes(df, garder_vides=False):
    """Itère sur les lignes en dict Python. Par défaut les valeurs vides sont RETIRÉES
    (MongoDB : on n'écrit pas le champ ; Cassandra : on n'écrit pas la colonne -> pas de tombstone)."""
    for rec in df.to_dict(orient="records"):
        if garder_vides:
            yield {k: (None if est_vide(v) else en_python(v)) for k, v in rec.items()}
        else:
            yield {k: en_python(v) for k, v in rec.items() if not est_vide(v)}
