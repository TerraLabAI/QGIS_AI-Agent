# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later





from __future__ import annotations

import re
import unicodedata


_FEEDBACK_PHRASES = (
    "does not work",
    "doesn't work",
    "doesn t work",
    "did not work",
    "didn't work",
    "didn t work",
    "not working",
    "stopped working",
    "ne marche pas",
    "ne fonctionne pas",
    "marche pas",
    "fonctionne pas",
    "no funciona",
    "nao funciona",
    "funktioniert nicht",
    "instead of",
    "au lieu de",
    "came out",
    "when exporting",
    "when running",
    "when saving",
    "when loading",
    "when i ",
    "quand j",
    "lors de",
    "nothing happened",
    "did nothing",
    "is empty",
    "was empty",
    "feature request",
    "good job",
    "well done",
    "thank you",
    "great tool",
    "nice tool",
    "good tool",
    "sign in",
    "log in",
    "timed out",
    "too slow",
    "trop lent",
    "wrong result",
    "bad result",
)

_FEEDBACK_WORDS = frozenset({
    "bug", "bugs", "crash", "crashed", "crashing", "crashes", "froze", "freeze", "frozen",
    "hang", "hung", "stuck", "error", "errors", "failed", "failure", "broken", "plante",
    "plantage", "erreur", "erreurs", "echec", "echoue", "bloque", "fige", "wrong",
    "incorrect", "rotated", "expected", "problem", "problems", "probleme", "problemes",
    "issue", "issues", "sorry", "uninstall", "refund", "billing", "subscription", "quota",
    "credit", "credits", "login", "activate", "activation", "license", "licence", "slow",
    "timeout", "traceback", "exception", "plugin", "extension", "great", "awesome",
    "amazing", "love", "loved", "thanks", "merci", "super", "genial", "parfait", "bravo",
    "helpful", "useful", "excellent", "terrible", "horrible", "useless", "worst",
    "feedback", "suggestion", "complaint", "unusable",
})


_TASK_VERBS = frozenset({

    "create", "make", "build", "generate", "draw", "add", "load", "import", "download",
    "fetch", "get", "find", "extract", "clip", "crop", "buffer", "dissolve", "merge",
    "union", "intersect", "join", "reproject", "convert", "export", "save", "style",
    "color", "colour", "symbolize", "label", "calculate", "compute", "measure", "count",
    "analyze", "analyse", "map", "plot", "show", "zoom", "filter", "select", "split",
    "simplify", "interpolate", "classify", "contour", "hillshade", "slope", "aspect",
    "watershed", "isochrone", "geocode", "segment", "detect", "vectorize", "print",

    "cree", "creer", "fais", "faire", "genere", "generer", "ajoute", "ajouter", "charge",
    "charger", "importe", "importer", "telecharge", "telecharger", "extrais", "extraire",
    "decoupe", "decouper", "fusionne", "fusionner", "reprojette", "reprojeter", "convertis",
    "convertir", "exporte", "exporter", "calcule", "calculer", "mesure", "mesurer", "compte",
    "compter", "analyser", "cartographie", "styler", "etiquette", "etiqueter",
    "filtre", "filtrer", "selectionne", "selectionner", "affiche", "afficher", "montre",
    "montrer", "detecte", "detecter", "trace", "tracer",

    "crea", "crear", "cria", "criar", "haz", "hacer", "gera", "gerar", "exporta",
    "exportar", "descarga", "descargar", "baixa", "baixar", "calcula", "calcular",
    "agrega", "agregar", "adiciona", "adicionar", "carga", "cargar", "carrega", "carregar",
    "extrae", "extrair", "recorta", "recortar", "reproyecta", "reprojetar", "muestra",
    "mostrar", "colorea", "estiliza", "erstelle", "berechne", "lade", "exportiere",
    "zeichne", "calcola", "scarica", "esporta", "aggiungi",
})


_GIS_NOUNS = frozenset({
    "buffer", "tampon", "layer", "layers", "couche", "couches", "camada", "camadas",
    "capa", "capas", "shapefile", "shp", "geojson", "gpkg", "geopackage", "kml", "kmz",
    "gpx", "dxf", "raster", "rasters", "vector", "vecteur", "dem", "dtm", "dsm", "mnt",
    "mns", "mne", "slope", "pente", "pendiente", "declividade", "aspect", "exposition",
    "hillshade", "ombrage", "contour", "contours", "courbe", "courbes", "isochrone",
    "isochrones", "watershed", "bassin", "ndvi", "ndwi", "sentinel", "landsat", "lidar",
    "osm", "openstreetmap", "overture", "ign", "cadastre", "cadastral", "parcel", "parcels",
    "parcelle", "parcelles", "building", "buildings", "batiment", "batiments", "road",
    "roads", "route", "routes", "river", "rivers", "riviere", "stream", "streams", "forest",
    "foret", "landuse", "polygon", "polygons", "polygone", "polygones", "polyline",
    "centroid", "centroids", "centroide", "heatmap", "choropleth", "choroplethe",
    "graduated", "categorized", "legend", "legende", "legenda", "leyenda", "scalebar",
    "layout", "basemap", "epsg", "wgs84", "lambert", "utm", "mercator", "crs", "scr",
    "projection", "area", "surface", "superficie", "distance", "perimeter", "perimetre",
    "elevation", "altitude", "attribute", "attribut", "table", "field", "champ", "join",
    "jointure", "clip", "intersection", "dissolve", "voronoi", "delaunay", "grid", "grille",
    "hex", "hexagon", "jpeg", "jpg", "png", "pdf", "geotiff", "tiff", "tif", "carte", "map",
    "mapa", "karte", "mappa", "commune", "communes", "quartier", "district", "districts",
})

_WORD_RE = re.compile(r"[a-z0-9]+")
_EPSG_RE = re.compile(r"\bepsg\s*:\s*\d+\b")
_MEASURE_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:m|km|ft|mi|ha|km2|m2|metres?|meters?|kilometres?|kilometers?)\b"
)


def _fold_ascii(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def looks_like_gis_prompt(text: str) -> bool:





    if not isinstance(text, str):
        return False
    cleaned = " ".join(text.split())
    if len(cleaned) < 8:
        return False
    folded = _fold_ascii(cleaned)
    words = _WORD_RE.findall(folded)
    if len(words) < 2:
        return False


    if any(phrase in folded for phrase in _FEEDBACK_PHRASES):
        return False
    word_set = set(words)
    if word_set & _FEEDBACK_WORDS:
        return False

    has_verb = bool(word_set & _TASK_VERBS)
    if not has_verb:
        return False

    return (
        bool(word_set & _GIS_NOUNS)
        or bool(_EPSG_RE.search(folded))
        or bool(_MEASURE_RE.search(folded))
    )


__all__ = ["looks_like_gis_prompt"]
