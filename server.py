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
    POST /api/recommend         recommendations for a GeoJSON Point, Polygon or MultiPolygon

Nothing in engine/ is modified: the server imports engine/recommend.py and calls
Recommender.recommend() unchanged. Only these files are public: the five frontend files
listed in FRONTEND_FILES and the images folder. The repository, engine/ and the other
data/ folders are not served.
"""
from __future__ import annotations

import math
import re
import sys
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
FRONTEND_FILES = ("index.html", "dashboard.html", "style.css", "logo.png", "ktm.mp4")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".avif", ".bmp", ".svg"}

POINT_SQUARE_M = 30.0        # a Point is analysed as a 30 m x 30 m square centred on it
MIN_SCORE_DEFAULT = 0.4      # only species scoring at least this are returned (0 returns all)
MAX_PARTS = 50               # MultiPolygon components per request
MAX_VERTICES = 5000          # vertices per polygon ring
# Same metre-per-degree constants the engine uses (exposureScore.Engine).
M_PER_DEG_LAT = 110540.0
M_PER_DEG_LON_AT_EQUATOR = 111320.0

# The engine modules import each other by bare name, so engine/ must be on the path.
sys.path.insert(0, str(ENGINE_DIR))
from recommend import Recommender  # noqa: E402  (import after the path change on purpose)

if not PATHS_FILE.is_file():
    raise SystemExit(f"Cannot find {PATHS_FILE}. Run server.py from a checkout that contains engine/Paths.txt.")
recommender = Recommender(paths_file=str(PATHS_FILE))   # absolute path; data paths resolve from engine/
SITE_TYPES = list(recommender.site_types)
GOALS = list(recommender.cfg["goals"])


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


def _square_around(lon: float, lat: float) -> list[list[float]]:
    half = POINT_SQUARE_M / 2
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