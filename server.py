"""GreenPrint KTM web server.

Serves the frontend, the plant images and the recommendation API from one address.

    pip install -r requirements.txt
    python server.py                      # then open http://localhost:8000/
    # or: uvicorn server:app --port 8000

Endpoints
    GET  /                      index.html
    GET  /dashboard.html        the map dashboard (also /style.css, /logo.png, /ktm.mp4 if present)
    GET  /plant-images/<file>   images from data/Plant Images
    GET  /api/options           site types, goals and defaults (used to fill the dashboard controls)
    GET  /api/debug/sources     quick check: ?lon=85.3674&lat=27.7197&size_m=1500 lists the industrial,
                                traffic and receptor points found around that spot (and the engine's own counts)
    POST /api/recommend         recommendations for a GeoJSON Point, Polygon or MultiPolygon.
                                Each result also carries "sources": the industrial, traffic and receptor
                                points behind the scores (lat/lon), which the dashboard draws as red dots.

Nothing in engine/ is modified: the server imports engine/recommend.py and calls
Recommender.recommend() unchanged. Only these files are public: the five frontend files
listed in FRONTEND_FILES and the images folder. The repository, engine/ and the other
data/ folders are not served.
"""
from __future__ import annotations

import math
import re
import sys
import traceback
import unicodedata
from pathlib import Path
from urllib.parse import quote

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
ENGINE_DIR = ROOT / "engine"
PATHS_FILE = ENGINE_DIR / "Paths.txt"          # capital P, exactly as in the repository
IMAGES_DIR = ROOT / "data" / "Plant Images"
IMAGES_URL = "/plant-images"
FRONTEND_FILES = ("index.html", "dashboard.html", "style.css", "logo.png","logo1.png", "ktm.mp4")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".avif", ".bmp", ".svg"}

POINT_SQUARE_M = 30.0        # a Point is analysed as a 30 m x 30 m square centred on it
MIN_SCORE_DEFAULT = 0.4      # only species scoring at least this are returned (0 returns all)
MAX_PARTS = 50               # MultiPolygon components per request
MAX_VERTICES = 5000          # vertices per polygon ring
SOURCE_LIMIT = 300           # most points returned per layer (industrial / traffic / receptor) per part
# Same metre-per-degree constants the engine uses (exposureScore.Engine).
M_PER_DEG_LAT = 110540.0
M_PER_DEG_LON_AT_EQUATOR = 111320.0

# The engine modules import each other by bare name, so engine/ must be on the path.
sys.path.insert(0, str(ENGINE_DIR))
from recommend import Recommender  # noqa: E402  (import after the path change on purpose)
import exposureScore  # noqa: E402  (only its _dist_to_polygon helper is reused; nothing is modified)

if not PATHS_FILE.is_file():
    raise SystemExit(f"Cannot find {PATHS_FILE}. Run server.py from a checkout that contains engine/Paths.txt.")
recommender = Recommender(paths_file=str(PATHS_FILE))   # absolute path; data paths resolve from engine/
SITE_TYPES = list(recommender.site_types)
GOALS = list(recommender.cfg["goals"])


# ------------------------------------------------- sources behind each score (map highlights)
def build_source_names(engine) -> dict:
    """{layer: {(x, y): name}} so a highlighted dot can show the name of the place, when one exists."""
    files = {"industrial": "places", "traffic": "points", "receptor": "places"}
    out: dict = {}
    for layer, key in files.items():
        if layer not in engine.layers:
            continue
        names: dict = {}
        try:
            data = engine._read(layer) or {}
            for p in data.get(key, []):
                label = p.get("name") or p.get("name:en") or p.get("road_name")
                if label:
                    names[engine.to_m(p["longitude"], p["latitude"])] = str(label)
        except Exception:        # names are a nicety; the dots still work without them
            names = {}
        out[layer] = names
    return out


def nearby_sources(engine, ring, names, limit: int = SOURCE_LIMIT) -> dict:
    """The points that feed the industrial / traffic / receptor scores for one polygon.

    Uses the same rule as the engine's own 'sources_in_range' count (a source counts when it lies
    within the layer's cutoff of the polygon), so the dots match the numbers shown in the popup.
    Strongest contributors come first; at most `limit` points are returned per layer.
    """
    poly_m = [engine.to_m(lon, lat) for lon, lat in ring]
    xs, ys = [p[0] for p in poly_m], [p[1] for p in poly_m]
    out: dict = {}
    for layer_name, layer in engine.layers.items():
        found = []
        for sx, sy, weight, category in layer._near(min(xs), min(ys), max(xs), max(ys)):
            dist = exposureScore._dist_to_polygon((sx, sy), poly_m)
            if dist < layer.cutoff:
                contribution = weight * (1 - dist / layer.cutoff) ** layer.power
                found.append((contribution, sx, sy, category, dist, weight))
        found.sort(key=lambda t: -t[0])
        lookup = names.get(layer_name, {})
        points = [{
            "lat": round(engine._lat0 + sy / engine._ky, 6),
            "lon": round(engine._lon0 + sx / engine._kx, 6),
            "category": category,
            "name": lookup.get((sx, sy)),
            "distance_m": round(dist),
            "weight": weight,
        } for _, sx, sy, category, dist, weight in found[:limit]]
        out[layer_name] = {"cutoff_m": layer.cutoff, "total_in_range": len(found),
                           "shown": len(points), "points": points}
    return out


SOURCE_NAMES = build_source_names(recommender.engine)


# ---------------------------------------------------------------- plant images
def normalise(text) -> str:
    """'Ficus_religiosa.JPG' stem and 'Ficus religiosa' both become 'ficus religiosa'."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def build_image_index(folder: Path) -> dict[str, str]:
    """normalised file stem -> exact file name. Only an exact name match counts."""
    index: dict[str, str] = {}
    if folder.is_dir():
        for file in sorted(folder.iterdir()):
            if file.is_file() and file.suffix.lower() in IMAGE_EXTENSIONS:
                index.setdefault(normalise(file.stem), file.name)
    return index


IMAGE_INDEX = build_image_index(IMAGES_DIR)


def image_url(scientific_name) -> str | None:
    """URL of this species' image, or None. Never falls back to another species."""
    name = IMAGE_INDEX.get(normalise(scientific_name))
    return f"{IMAGES_URL}/{quote(name)}" if name else None


def with_image(rec: dict) -> dict:
    """Copy of a recommendation with image_url added; every engine field is left as it was."""
    url = image_url(rec.get("scientific_name"))
    return {**rec, "image_url": url, "image_path": url}


# -------------------------------------------------------------------- geometry
class GeometryError(ValueError):
    pass


def _coordinate(raw, where: str) -> tuple[float, float]:
    """One GeoJSON position [longitude, latitude(, altitude)] -> (lon, lat)."""
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        raise GeometryError(f"{where}: each coordinate must be [longitude, latitude]")
    lon, lat = raw[0], raw[1]
    for value in (lon, lat):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise GeometryError(f"{where}: coordinates must be finite numbers, got {raw!r}")
    if not -180 <= lon <= 180 or not -90 <= lat <= 90:
        raise GeometryError(f"{where}: coordinate out of range (longitude {lon}, latitude {lat}). "
                            "Order must be [longitude, latitude].")
    return float(lon), float(lat)


def _ring(raw, where: str) -> list[list[float]]:
    """Validate a ring, drop repeated points and the duplicate closing point."""
    if not isinstance(raw, list):
        raise GeometryError(f"{where}: a ring must be a list of coordinates")
    if len(raw) > MAX_VERTICES:
        raise GeometryError(f"{where}: more than {MAX_VERTICES} vertices")
    points: list[tuple[float, float]] = []
    for item in raw:
        point = _coordinate(item, where)
        if not points or point != points[-1]:
            points.append(point)
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    if len(points) < 3:
        raise GeometryError(f"{where}: a polygon needs at least 3 distinct vertices")
    twice_area = sum(points[i][0] * points[(i + 1) % len(points)][1]
                     - points[(i + 1) % len(points)][0] * points[i][1] for i in range(len(points)))
    if abs(twice_area) < 1e-14:
        raise GeometryError(f"{where}: the polygon has no area (all vertices lie on one line)")
    return [[lon, lat] for lon, lat in points]


def _square_around(lon: float, lat: float, side: float = POINT_SQUARE_M) -> list[list[float]]:
    half = side / 2
    d_lat = half / M_PER_DEG_LAT
    d_lon = half / (M_PER_DEG_LON_AT_EQUATOR * max(math.cos(math.radians(lat)), 1e-6))
    return [[lon - d_lon, lat - d_lat], [lon + d_lon, lat - d_lat],
            [lon + d_lon, lat + d_lat], [lon - d_lon, lat + d_lat]]


def _polygon_part(rings, where: str) -> dict:
    if not isinstance(rings, list) or not rings:
        raise GeometryError(f"{where}: a polygon needs a list of rings")
    warnings = []
    if len(rings) > 1:
        warnings.append(f"{len(rings) - 1} hole(s) ignored: the engine analyses the outer ring only")
    return {"kind": "polygon", "ring": _ring(rings[0], where), "warnings": warnings}


def split_geometry(geometry: dict) -> list[dict]:
    """GeoJSON Point / Polygon / MultiPolygon -> a list of parts, each one ring of [lon, lat]."""
    if not isinstance(geometry, dict):
        raise GeometryError("geometry must be a GeoJSON object")
    if geometry.get("type") == "Feature":
        geometry = geometry.get("geometry") or {}
    kind, coords = geometry.get("type"), geometry.get("coordinates")
    if kind == "Point":
        lon, lat = _coordinate(coords, "Point")
        return [{"kind": "point", "ring": _square_around(lon, lat),
                 "warnings": [f"point analysed as a {POINT_SQUARE_M:g} m x {POINT_SQUARE_M:g} m square"]}]
    if kind == "Polygon":
        return [_polygon_part(coords, "Polygon")]
    if kind == "MultiPolygon":
        if not isinstance(coords, list) or not coords:
            raise GeometryError("MultiPolygon needs a non-empty list of polygons")
        if len(coords) > MAX_PARTS:
            raise GeometryError(f"MultiPolygon has more than {MAX_PARTS} components")
        return [_polygon_part(poly, f"MultiPolygon component {i}") for i, poly in enumerate(coords)]
    raise GeometryError(f"Unsupported geometry type {kind!r}. Use Point, Polygon or MultiPolygon.")


# ------------------------------------------------------------------------- API
class RecommendRequest(BaseModel):
    geometry: dict
    site_type: str | None = None
    goal: str = "balanced"
    water_available: bool | None = None
    overhead_wires: bool | None = None
    street_canyon: bool | None = None
    top_n: int | None = Field(None, ge=1, le=500, description="cap on results per part; default: all")
    min_score: float = Field(MIN_SCORE_DEFAULT, ge=0, le=1)


app = FastAPI(title="GreenPrint KTM", docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")


@app.get("/api/options")
def options():
    descriptions = recommender.meta.get("site_types", {})
    return {
        "site_types": [{"id": s, "description": descriptions.get(s, "")} for s in SITE_TYPES],
        "goals": GOALS,
        "min_score_default": MIN_SCORE_DEFAULT,
        "point_square_m": POINT_SQUARE_M,
        "species_count": len(recommender.species),
        "species_with_image": sum(image_url(s["scientific_name"]) is not None for s in recommender.species),
    }


@app.get("/api/debug/sources", include_in_schema=False)
def debug_sources(lon: float, lat: float, size_m: float = 1500.0):
    """Open in the browser to see what the engine data holds around a spot, without the dashboard."""
    if not 50 <= size_m <= 5000:
        raise HTTPException(422, "size_m must be between 50 and 5000")
    try:
        ring = _square_around(lon, lat, size_m)
        found = nearby_sources(recommender.engine, ring, SOURCE_NAMES)
        scored = recommender.engine.score_polygon(ring)
    except Exception as exc:
        traceback.print_exc()
        raise HTTPException(500, f"{type(exc).__name__}: {exc}") from exc
    details = scored.get("details") if isinstance(scored.get("details"), dict) else {}
    layers = {}
    for name, info in found.items():
        det = details.get(name)
        layers[name] = {
            "engine_sources_in_range": det.get("sources_in_range") if isinstance(det, dict) else None,
            "points_found": info["total_in_range"], "points_returned": info["shown"],
            "cutoff_m": info["cutoff_m"], "sample": info["points"][:3]}
    return {"centre": [lon, lat], "size_m": size_m, "boundary": scored.get("boundary"), "layers": layers}


@app.post("/api/recommend")
def recommend(req: RecommendRequest):
    if req.site_type is not None and req.site_type not in SITE_TYPES:
        raise HTTPException(422, f"Unknown site_type '{req.site_type}'. Use one of: {', '.join(SITE_TYPES)}")
    if req.goal not in GOALS:
        raise HTTPException(422, f"Unknown goal '{req.goal}'. Use one of: {', '.join(GOALS)}")
    try:
        parts = split_geometry(req.geometry)
    except GeometryError as exc:
        raise HTTPException(422, str(exc)) from exc

    results = []
    for index, part in enumerate(parts):
        entry = {"component": index, "input_kind": part["kind"], "analysed_ring": part["ring"],
                 "warnings": part["warnings"]}
        try:
            out = recommender.recommend(
                part["ring"], site_type=req.site_type, goal=req.goal,
                top_n=len(recommender.species),          # get everything, then apply the score floor
                water_available=req.water_available, overhead_wires=req.overhead_wires,
                street_canyon=req.street_canyon)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:  # an engine failure should not leak a traceback to the browser
            raise HTTPException(500, f"Recommendation engine failed: {type(exc).__name__}: {exc}") from exc

        if "error" in out:                      # e.g. polygon outside the valley: reported per part
            entry.update(error=out["error"], site=out["site"])
            results.append(entry)
            continue

        eligible = out["recommendations"]                      # every species the engine kept, ranked
        kept = [r for r in eligible if r["score"] >= req.min_score]
        shown = kept[:req.top_n] if req.top_n else kept
        out["recommendations"] = [with_image(r) for r in shown]   # scores and ranks untouched
        out["palette"] = [with_image(r) for r in out["palette"]]
        entry.update(out)
        try:
            entry["sources"] = nearby_sources(recommender.engine, part["ring"], SOURCE_NAMES)
        except Exception as exc:   # the dots are optional: never fail a recommendation because of them,
            traceback.print_exc()  # but say what went wrong (in this console and in the response)
            entry["sources"] = None
            entry["sources_error"] = f"{type(exc).__name__}: {exc}"
        entry["filter"] = {"min_score": req.min_score, "top_n": req.top_n,
                           "eligible": len(eligible), "at_or_above_min_score": len(kept),
                           "returned": len(shown)}
        results.append(entry)
    return {"results": results}


# ------------------------------------------------------------- static frontend
def _file_route(path: Path):
    def handler():
        return FileResponse(path)
    return handler


for _name in FRONTEND_FILES:                     # an explicit whitelist, never the whole folder
    _file = ROOT / _name
    if _file.is_file():
        app.add_api_route(f"/{_name}", _file_route(_file), methods=["GET"], include_in_schema=False)
        if _name == "index.html":
            app.add_api_route("/", _file_route(_file), methods=["GET"], include_in_schema=False)
    else:
        print(f"note: {_name} not found next to server.py; it will not be served")

if IMAGES_DIR.is_dir():
    app.mount(IMAGES_URL, StaticFiles(directory=IMAGES_DIR), name="plant-images")
else:
    print(f"note: {IMAGES_DIR} not found; recommendations will have image_url = null")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)