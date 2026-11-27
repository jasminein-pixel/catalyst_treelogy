"""GreenPrint KTM recommendation engine (standard library only).

Usage:
    python engine.py check     --species SpeciesData.json
    python engine.py plan      --species ... --roads ... --industry ... --sites sites.json
    python engine.py recommend --species SpeciesData.json --roads roads.json \
        --industry industry.json --soil ringroad_soil_polygons.geojson --lat 27.7414 --lon 85.3383
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

# ---- Assumptions (not from your data; tune with planners) -------------------
# OSM-style road_tier -> (traffic exposure 0-1, inferred site type)
ROAD_TIERS = {
    "motorway": (1.0, "roadside_strip"),
    "trunk": (1.0, "roadside_strip"),
    "primary": (0.9, "roadside_strip"),
    "secondary": (0.7, "roadside_strip"),
    "tertiary": (0.55, "roadside_strip"),
    "unclassified": (0.35, "narrow_street"),
    "residential": (0.25, "narrow_street"),
    "living_street": (0.15, "narrow_street"),
    "service": (0.15, "narrow_street"),
}
UNKNOWN_TIER = (0.3, "narrow_street")
# industrial category -> (emission weight 0-1, influence radius in metres)
SOURCES = {
    "chimney": (1.0, 500),
    "power plant/generator": (0.8, 400),
    "factory/works": (0.8, 400),
    "industrial area": (0.8, 400),
    "industrial/warehouse building": (0.4, 200),
    "fuel station": (0.25, 100),
    "craft/workshop": (0.1, 75),
    "wastewater plant": (0.0, 0),  # not a dust/PM source
}
ROADSIDE_M = 30          # a cell this close to a road point is roadside
BUFFER_TRIGGER = 0.4     # industrial score that makes an off-road cell a buffer
CONDITIONAL_FACTOR = 0.75
CANYON_FACTOR = 0.85
SOIL_MISMATCH_FACTOR = 0.9  # soft penalty: mapped soil may differ from the planting pit
AIR_COMPONENTS = ("dust_function", "winter_foliage", "pollution_tolerance")

# ---- Species schema ---------------------------------------------------------
# Field -> candidate dotted paths, then a bare key searched anywhere in a record.
FIELDS = {
    "suitability": ["site_suitability.by_site_type"],
    "scores": ["scores_0to1"],
    "climate_fit": ["kathmandu_fit.climate_fit"],
    "invasive": ["risks_and_nuisances.invasiveness.class",
                 "risks_and_nuisances.invasiveness",
                 "risks_and_nuisances.invasiveness_class", "invasiveness_class"],
    "frost": ["frost_tolerance_class"],
    "canyon": ["street_canyon_suitable"],
    "wires": ["overhead_wire_compatible"],
    "confidence": ["data_quality.overall_confidence", "data_quality.overall",
                   "overall_confidence"],
    "dust_basis": ["air_quality_function.dust_capture.basis"],
    "foliage": ["kathmandu_fit.winter_foliage.foliage_cover_nov_apr"],
    "unit": ["planting_spec.planting_unit", "planting_unit"],
    "labour": ["maintenance_labour_class"],
    "scientific": ["scientific_name", "names.scientific", "scientific"],
    "common": ["common_name", "names.english", "common_name_english", "english"],
    "family": ["family", "taxonomy.family"],
    "growth_form": ["growth_form", "plant_form", "growth_habit"],
}
# Without these the engine cannot filter safely, so loading stops.
REQUIRED = ("suitability", "scores", "climate_fit", "invasive", "frost", "canyon")


class SchemaError(ValueError):
    pass


def _walk(node):
    """Yield every dict nested anywhere inside node."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def lookup(record: dict, name: str):
    for path in FIELDS[name]:
        node = record
        for key in path.split("."):
            node = node.get(key) if isinstance(node, dict) else None
        if node is not None:
            return node
    bare = FIELDS[name][-1].split(".")[-1]
    return next((d[bare] for d in _walk(record) if d.get(bare) is not None), None)


def _text(value) -> str:
    return str(value).strip().lower() if value is not None else "unknown"


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise SchemaError(f"{path} is not valid JSON (line {exc.lineno}): {exc.msg}") from exc


class SpeciesDB:
    def __init__(self, data: dict):
        self.meta = data.get("metadata", {})
        scoring = self.meta.get("scoring", {})
        self.weights = scoring.get("default_weights")
        if not self.weights:
            raise SchemaError("metadata.scoring.default_weights is missing")
        # Excluded species use KTM-EX ids and are therefore never loaded.
        found = {d["id"]: d for d in _walk(data)
                 if str(d.get("id", "")).startswith("KTM-SP-") and len(d) > 3}
        self.species = list(found.values())
        if not self.species:
            raise SchemaError("no species records with ids like KTM-SP-001 found")
        missing = [f for f in REQUIRED if not self.coverage()[f]]
        if missing:
            raise SchemaError(
                "required fields not found in any record: " + ", ".join(missing)
                + ". Edit FIELDS in engine.py to match your file.")

    def coverage(self) -> dict:
        counts = {f: sum(lookup(s, f) is not None for s in self.species) for f in FIELDS}
        counts["soil"] = sum(bool(soil_text(s)) for s in self.species)
        return counts


# ---- Soil -------------------------------------------------------------------
def soil_text(record: dict) -> str:
    """Join every soil or texture value under water_sun_soil, whatever its exact key."""
    def strings(node):
        if isinstance(node, str):
            yield node
        elif isinstance(node, (list, dict)):
            for value in node.values() if isinstance(node, dict) else node:
                yield from strings(value)
    section = record.get("water_sun_soil")
    if not isinstance(section, dict):
        return ""
    return "; ".join(t for k, v in section.items()
                     if re.search("soil|texture", k, re.I) for t in strings(v)).lower()


def soil_match(text: str, soil: str) -> str:
    """Return match, not_listed or unclear for a species soil description."""
    text, soil = (re.sub(r"[-_\s]+", " ", v.lower()) for v in (text, soil))
    # Negated wording cannot be read reliably by keywords.
    if not text or re.search(r"\b(avoid\w*|not|intolerant|except|poor\w* on|dislikes?)\b", text):
        return "unclear"
    if re.search(r"\b(any|most|wide range|variety of|all) (\w+ )?(soils?|types|textures)", text):
        return "match"
    named = set()
    # Longest names first, so "sandy clay loam" is not also read as "clay loam".
    for name in ("sandy clay loam", "silty clay loam", "sandy loam", "clay loam",
                 "silt loam", "silty loam"):
        if re.search(rf"\b{name}\b", text):
            named.add(name)
            text = re.sub(rf"\b{name}\b", " ", text)
    if soil in named or re.search(r"\bloam(s|y)?\b", text):
        return "match"
    if ("sand" in soil and re.search(r"\bsand(y|s)?\b", text)
            or "clay" in soil and re.search(r"\bclay(s|ey)?\b", text)):
        return "match"
    return "not_listed" if named or re.search(r"\b(sand|sandy|clay|silt|silty)\b", text) else "unclear"


def load_soil(path) -> list[tuple[dict, list]]:
    """Read a GeoJSON FeatureCollection as (properties, polygons) pairs."""
    try:
        areas = []
        for feature in read_json(path)["features"]:
            shape, props = feature["geometry"], feature["properties"]
            coords = shape["coordinates"]
            polygons = {"Polygon": [coords], "MultiPolygon": coords}[shape["type"]]
            areas.append(({"soil_name": props["soil_name"],
                           "soil_class": props["soil_class"]}, polygons))
    except (KeyError, TypeError) as exc:
        raise SchemaError(f"{path}: expected soil polygons with soil_class and soil_name "
                          f"(problem: {exc})") from exc
    if not areas:
        raise SchemaError(f"{path}: no soil features")
    return areas


def _inside(lon, lat, ring) -> bool:
    """Ray casting: an odd number of edge crossings means inside."""
    inside = False
    for (x1, y1, *_), (x2, y2, *_) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def soil_at(lat, lon, areas) -> dict | None:
    for props, polygons in areas:
        # First ring is the outline; any further rings are holes.
        if any(_inside(lon, lat, rings[0])
               and not any(_inside(lon, lat, hole) for hole in rings[1:])
               for rings in polygons):
            return props
    return None


# ---- Geography --------------------------------------------------------------
def metres(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6_371_000 * math.asin(math.sqrt(a))


def load_points(path, required: str) -> list[dict]:
    """Find every record with coordinates and the required key, at any depth."""
    points = [d for d in _walk(read_json(path))
              if required in d and isinstance(d.get("latitude"), (int, float))
              and isinstance(d.get("longitude"), (int, float))]
    if not points:
        raise SchemaError(f"{path}: no records with latitude, longitude and {required}")
    return points


@dataclass
class Site:
    latitude: float
    longitude: float
    site_type: str
    exposure: float
    is_roadside: bool
    road_name: str | None = None
    road_tier: str | None = None
    road_distance_m: float | None = None
    industry_score: float = 0.0
    is_ring_road: bool = False
    notes: list[str] = field(default_factory=list)
    soil_name: str | None = None
    soil_class: int | None = None


def describe_site(lat, lon, roads, industry, site_type=None, soil=None) -> Site:
    road = min(roads, key=lambda r: metres(lat, lon, r["latitude"], r["longitude"]),
               default=None)
    distance = metres(lat, lon, road["latitude"], road["longitude"]) if road else None
    tier = _text(road.get("road_tier")).removesuffix("_link") if road else None
    traffic, road_site = ROAD_TIERS.get(tier, UNKNOWN_TIER)
    near = distance is not None and distance <= ROADSIDE_M
    # Full traffic exposure at the road, fading to zero at 200 m.
    traffic *= max(0.0, min(1.0, (200 - distance) / (200 - ROADSIDE_M))) if road else 0

    industrial = 0.0
    for place in industry:
        weight, radius = SOURCES.get(place["category"], (0.0, 0))
        if radius:
            d = metres(lat, lon, place["latitude"], place["longitude"])
            industrial = max(industrial, weight * max(0.0, 1 - d / radius))

    notes = []
    if site_type is None:
        if near:
            site_type = road_site
        elif industrial >= BUFFER_TRIGGER:
            site_type = "industrial_buffer"
        else:
            site_type = "vacant_public_land"
        notes.append(f"site type '{site_type}' is inferred; confirm width and land use on site")
    if road and not near:
        notes.append(f"nearest road point is {distance:.0f} m away; sparse points can hide a closer road")

    ground = (soil_at(lat, lon, soil) or {}) if soil else {}
    if soil and not ground:
        notes.append("outside the mapped soil polygons: soil not used")

    name = road.get("road_name") if road else None
    ring = near and any(k in (name or "").lower() for k in ("ring road", "ringroad", "चक्रपथ"))
    return Site(
        lat, lon, site_type,
        exposure=round(1 - (1 - traffic) * (1 - industrial), 3),
        is_roadside=near, road_name=name if near else None,
        road_tier=tier if near else None,
        road_distance_m=None if distance is None else round(distance, 1),
        industry_score=round(industrial, 3), is_ring_road=ring, notes=notes,
        soil_name=ground.get("soil_name"), soil_class=ground.get("soil_class"))


# ---- Recommendation ---------------------------------------------------------
class Recommender:
    def __init__(self, db: SpeciesDB):
        self.db = db

    def cost(self, record) -> float | None:
        """Five-year labour cost per unit (private minimum wage), from metadata model."""
        model = self.db.meta.get("labour_and_cost_model", {})
        unit, labour = lookup(record, "unit"), _text(lookup(record, "labour"))
        try:
            days = (model["planting_person_days_per_unit"][unit]
                    + 3 * model["establishment_person_days_per_unit_per_year_years_1_3"][unit][labour]
                    + 2 * model["mature_person_days_per_unit_per_year_year_4_plus"][unit][labour])
            return round(days * model["wage_scenarios"]["private_min_wage"]["npr_per_person_day"])
        except (KeyError, TypeError):
            return None

    def evaluate(self, record, site: Site, sheltered=False, wires=False):
        """Return a scored recommendation, or (None, rejection reason)."""
        rating = _text((lookup(record, "suitability") or {}).get(site.site_type))
        if rating not in ("good", "conditional"):
            return None, f"site rating is {rating}"
        invasive = _text(lookup(record, "invasive"))
        if invasive in ("high", "unknown"):
            return None, f"invasiveness is {invasive}"
        frost = _text(lookup(record, "frost"))
        if not sheltered and frost in ("tender", "unknown"):
            return None, f"frost tolerance is {frost}"
        canyon = _text(lookup(record, "canyon"))
        narrow = site.site_type == "narrow_street"
        if narrow and canyon in ("no", "unknown"):
            return None, f"street canyon suitability is {canyon}"
        wire = _text(lookup(record, "wires"))
        if wires and wire not in ("yes", "with_pruning"):
            return None, f"overhead wire compatibility is {wire}"

        scores = lookup(record, "scores")
        absent = [k for k in self.db.weights if not isinstance(scores.get(k), (int, float))]
        if absent:
            return None, "missing score components: " + ", ".join(absent)
        # Dirtier sites give air-quality components up to double weight.
        weights = {k: w * (1 + site.exposure if k in AIR_COMPONENTS else 1)
                   for k, w in self.db.weights.items()}
        parts = {k: weights[k] * scores[k] / sum(weights.values()) for k in weights}

        fit = soil_match(soil_text(record), site.soil_name) if site.soil_name else None

        scoring = self.db.meta["scoring"]
        climate = {"high": 1.0, "moderate": 0.9, "marginal": 0.7}
        evidence = {"high": 1.0, "medium": 0.92, "low": 0.85}
        confidence = _text(lookup(record, "confidence"))
        score = (sum(parts.values())
                 * climate.get(_text(lookup(record, "climate_fit")), 0.7)
                 * evidence.get(confidence, 0.85)
                 * (CONDITIONAL_FACTOR if rating == "conditional" else 1)
                 * (CANYON_FACTOR if narrow and canyon == "conditional" else 1)
                 * (SOIL_MISMATCH_FACTOR if fit == "not_listed" else 1))

        top = sorted(parts, key=parts.get, reverse=True)[:3]
        reasons = [f"rated {rating} for {site.site_type}"]
        reasons += [f"{k.replace('_', ' ')} {scores[k]:.2f}" for k in top]
        flags = []
        basis = _text(lookup(record, "dust_basis"))
        if not basis.startswith("measured"):
            flags.append(f"dust capture not measured (basis: {basis})")
        if confidence in ("low", "unknown"):
            flags.append(f"data confidence {confidence}")
        if invasive != "none":
            flags.append(f"invasiveness {invasive}: monitor")
        if frost == "tender":
            flags.append("frost tender: sheltered spot only")
        if wires and wire == "with_pruning":
            flags.append("needs regular pruning under wires")
        if scoring.get("status"):
            flags.append("ranking weights are a starter heuristic")

        if fit == "match":
            reasons.append(f"soil text fits {site.soil_name}")
        elif fit == "not_listed":
            flags.append(f"{site.soil_name} not listed for this species: test the soil")
        elif fit == "unclear":
            flags.append(f"soil fit for {site.soil_name} unclear: no score change")

        scientific = lookup(record, "scientific") or record["id"]
        return {
            "id": record["id"], "scientific_name": scientific,
            "common_name": lookup(record, "common"), "family": lookup(record, "family"),
            "score": round(score, 4), "soil_fit": fit, "winter_foliage": lookup(record, "foliage"),
            "five_year_labour_npr_per_unit": self.cost(record),
            "reasons": reasons, "flags": flags,
        }, None

    def recommend(self, site: Site, top=5, tree_only=False, **options) -> dict:
        accepted, rejected = [], Counter()
        for record in self.db.species:
            if tree_only and _text(lookup(record, "growth_form")) != "tree":
                rejected["growth form is not tree or is unknown"] += 1
                continue
            result, why = self.evaluate(record, site, **options)
            if result:
                accepted.append(result)
            else:
                rejected[why] += 1
        accepted.sort(key=lambda r: (-r["score"], r["id"]))
        return {"site": asdict(site), "recommendations": accepted[:top],
                "eligible_count": len(accepted), "rejected": dict(rejected)}

    def plan(self, sites: list[Site], **options) -> list[dict]:
        """One planting per site, capped at 10% species, 20% genus, 30% family."""
        limits = [max(1, int(len(sites) * share)) for share in (0.1, 0.2, 0.3)]
        used = [Counter(), Counter(), Counter()]
        chosen = [None] * len(sites)
        # Most exposed sites get first choice.
        for i in sorted(range(len(sites)), key=lambda i: -sites[i].exposure):
            ranked = self.recommend(sites[i], top=len(self.db.species), **options)
            for item in ranked["recommendations"]:
                species = str(item["scientific_name"])
                keys = (item["id"], species.split()[0], item["family"])
                if all(k is None or used[n][k] < limits[n] for n, k in enumerate(keys)):
                    for n, k in enumerate(keys):
                        used[n][k] += 1
                    chosen[i] = item
                    break
        return [{"site": asdict(s), "planting": c,
                 "note": None if c else "no eligible species within diversity limits"}
                for s, c in zip(sites, chosen)]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="GreenPrint KTM recommender")
    parser.add_argument("command", choices=["check", "recommend", "plan", "analyze-area"])
    parser.add_argument("--species", required=True)
    parser.add_argument("--roads")
    parser.add_argument("--industry")
    parser.add_argument("--soil", help="soil polygons (GeoJSON)")
    parser.add_argument("--sites", help="JSON list of {latitude, longitude, site_type?}")
    parser.add_argument("--boundary", help="selected area Polygon/MultiPolygon GeoJSON")
    parser.add_argument("--candidate-spaces", help="GeoJSON polygons explicitly mapped as potential planting spaces")
    parser.add_argument("--buildings", help="optional building-footprint polygons to exclude")
    parser.add_argument("--existing-green", help="optional existing-vegetation polygons to exclude")
    parser.add_argument("--road-areas", help="optional road-carriageway polygons to exclude")
    parser.add_argument("--output", help="optional path for JSON output")
    parser.add_argument("--lat", type=float)
    parser.add_argument("--lon", type=float)
    parser.add_argument("--site-type")
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--sheltered", action="store_true")
    parser.add_argument("--wires", action="store_true")
    args = parser.parse_args(argv)
    try:
        db = SpeciesDB(read_json(args.species))
        if args.command == "check":
            print(f"{len(db.species)} species loaded")
            for name, count in db.coverage().items():
                print(f"  {name:12} {count}/{len(db.species)}")
            return 0
        if args.command == "analyze-area":
            if not args.boundary:
                parser.error("analyze-area requires --boundary")
            try:
                from area_analysis import analyze_area
            except ImportError as exc:
                raise SchemaError(
                    "Polygon analysis requires Shapely and PyProj. Install with: "
                    "python -m pip install shapely pyproj"
                ) from exc
            roads = load_points(args.roads, "road_tier") if args.roads else []
            industry = load_points(args.industry, "category") if args.industry else []
            engine = Recommender(db)
            result = analyze_area(
                args.boundary, db, engine,
                candidate_spaces_path=args.candidate_spaces,
                soil_path=args.soil,
                buildings_path=args.buildings,
                existing_green_path=args.existing_green,
                road_areas_path=args.road_areas,
                roads=roads, industry=industry, top=args.top,
                sheltered=args.sheltered, wires=args.wires,
            )
            rendered = json.dumps(result, ensure_ascii=False, indent=2)
            if args.output:
                Path(args.output).write_text(rendered + "\n", encoding="utf-8")
            print(rendered)
            return 0
        point = [args.lat, args.lon] if args.command == "recommend" else [args.sites]
        if None in (args.roads, args.industry, *point):
            parser.error("need --roads, --industry and "
                         + ("--lat, --lon" if args.command == "recommend" else "--sites"))
        cells = ([{"latitude": args.lat, "longitude": args.lon}]
                 if args.command == "recommend" else load_points(args.sites, "latitude"))
        roads = load_points(args.roads, "road_tier")
        industry = load_points(args.industry, "category")
        soil = load_soil(args.soil) if args.soil else None
        known = db.meta.get("site_types", {})
        sites = []
        for cell in cells:
            kind = cell.get("site_type") or args.site_type
            if kind and known and kind not in known:
                parser.error(f"unknown site type '{kind}'; use one of: " + ", ".join(known))
            sites.append(describe_site(cell["latitude"], cell["longitude"],
                                       roads, industry, kind, soil))
        engine = Recommender(db)
        options = {"sheltered": args.sheltered, "wires": args.wires}
        result = (engine.recommend(sites[0], args.top, **options)
                  if args.command == "recommend" else engine.plan(sites, **options))
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, SchemaError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
