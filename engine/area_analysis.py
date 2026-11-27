"""Polygon-based GreenPrint KTM site analysis.

GeoJSON inputs are assumed to use WGS84 longitude/latitude (EPSG:4326).
Candidate planting spaces must be supplied explicitly; the selected boundary
alone is never treated as available planting land.
"""
from __future__ import annotations

import json
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import mapping, shape
from shapely.ops import transform, unary_union

SOURCE_CRS = "EPSG:4326"
METRIC_CRS = "EPSG:32645"  # UTM 45N, appropriate for Kathmandu
TO_METRIC = Transformer.from_crs(SOURCE_CRS, METRIC_CRS, always_xy=True).transform
TO_WGS84 = Transformer.from_crs(METRIC_CRS, SOURCE_CRS, always_xy=True).transform


class AreaInputError(ValueError):
    """Invalid or incompatible polygon input."""


def _read_geojson(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AreaInputError(f"Cannot read GeoJSON {path}: {exc}") from exc
    return data


def _features(data):
    if data.get("type") == "FeatureCollection":
        return data.get("features", [])
    if data.get("type") == "Feature":
        return [data]
    if data.get("type") in ("Polygon", "MultiPolygon"):
        return [{"type": "Feature", "properties": {}, "geometry": data}]
    raise AreaInputError("Expected a GeoJSON Polygon, MultiPolygon, Feature or FeatureCollection")


def _polygonal(geom, label):
    if geom.is_empty:
        raise AreaInputError(f"{label} geometry is empty")
    if not geom.is_valid:
        # make_valid is available in newer Shapely; buffer(0) is a fallback.
        try:
            from shapely import make_valid
            geom = make_valid(geom)
        except ImportError:
            geom = geom.buffer(0)
    if geom.geom_type == "GeometryCollection":
        parts = [g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon")]
        geom = unary_union(parts) if parts else geom
    if geom.geom_type not in ("Polygon", "MultiPolygon") or geom.is_empty:
        raise AreaInputError(f"{label} must resolve to a non-empty Polygon or MultiPolygon")
    if not geom.is_valid:
        raise AreaInputError(f"{label} is invalid and could not be repaired")
    return geom


def _load_polygon_layer(path, label):
    if not path:
        return []
    data = _read_geojson(path)
    result = []
    for feature in _features(data):
        if not feature or not feature.get("geometry"):
            continue
        geom = _polygonal(shape(feature["geometry"]), label)
        result.append((transform(TO_METRIC, geom), feature.get("properties") or {}))
    return result


def _soil_layer(path):
    if not path:
        return []
    rows = _load_polygon_layer(path, "soil")
    output = []
    for geom, props in rows:
        if "soil_name" not in props or "soil_class" not in props:
            raise AreaInputError(
                "Soil GeoJSON features must contain soil_name and soil_class properties"
            )
        output.append((geom, {
            "soil_name": props["soil_name"],
            "soil_class": props["soil_class"],
        }))
    return output


def _load_boundary(path):
    data = _read_geojson(path)
    features = _features(data)
    if len(features) != 1:
        raise AreaInputError("Boundary file must contain exactly one Polygon/MultiPolygon feature")
    feature = features[0]
    if not feature.get("geometry"):
        raise AreaInputError("Boundary feature has no geometry")
    geom = _polygonal(shape(feature["geometry"]), "boundary")
    return transform(TO_METRIC, geom)


def _load_exclusions(paths):
    geometries = []
    for path in paths:
        if path:
            geometries.extend(geom for geom, _ in _load_polygon_layer(path, path))
    return unary_union(geometries) if geometries else None


def _soil_composition(zone, soil_rows):
    covered = 0.0
    by_class = {}
    for soil_geom, props in soil_rows:
        overlap = zone.intersection(soil_geom)
        area = overlap.area
        if area <= 0:
            continue
        key = (str(props["soil_class"]), str(props["soil_name"]))
        by_class[key] = by_class.get(key, 0.0) + area
        covered += area

    total = zone.area
    items = [
        {
            "soil_class": key[0],
            "soil_name": key[1],
            "area_m2": round(area, 2),
            "percent_of_zone": round(100 * area / total, 2) if total else 0.0,
            "percent_of_mapped_soil": round(100 * area / covered, 2) if covered else 0.0,
        }
        for key, area in sorted(by_class.items(), key=lambda item: -item[1])
    ]
    return {
        "classes": items,
        "mapped_coverage_percent": round(100 * covered / total, 2) if total else 0.0,
        "unmapped_area_m2": round(max(0.0, total - covered), 2),
        "note": "Soil classes describe mapped texture only; they do not establish pH, nutrients, contamination or planting-pit conditions.",
    }


def _dominant_soil(composition):
    classes = composition["classes"]
    return classes[0] if classes else None


def _site_for_zone(zone, props, roads, industry, soil_rows):
    centroid = zone.representative_point()
    lon, lat = TO_WGS84(centroid.x, centroid.y)
    site_type = props.get("site_type") or "vacant_public_land"
    soil_comp = _soil_composition(zone, soil_rows)
    dominant = _dominant_soil(soil_comp)

    # Existing point-based context logic remains available. A zone's dominant
    # soil is used for the legacy scorer; the full mixture is reported separately.
    import engine as engine_module
    site = engine_module.describe_site(
        lat, lon, roads, industry, site_type=site_type,
        soil=None,
    )
    if dominant:
        site.soil_name = dominant["soil_name"]
        try:
            site.soil_class = int(dominant["soil_class"])
        except (TypeError, ValueError):
            site.soil_class = None
    else:
        site.notes.append("no mapped soil polygon overlaps this candidate zone")

    if soil_comp["mapped_coverage_percent"] < 100:
        site.notes.append("soil coverage is partial; recommendations use the dominant mapped class only")
    return site, soil_comp


def analyze_area(
    boundary_path,
    species_db,
    recommender,
    candidate_spaces_path=None,
    soil_path=None,
    buildings_path=None,
    existing_green_path=None,
    road_areas_path=None,
    roads=None,
    industry=None,
    top=5,
    sheltered=False,
    wires=False,
):
    """Analyze explicit candidate-space polygons clipped to a selected boundary."""
    boundary = _load_boundary(boundary_path)
    soil_rows = _soil_layer(soil_path)
    roads = roads or []
    industry = industry or []
    exclusions = _load_exclusions([buildings_path, existing_green_path, road_areas_path])

    limitations = []
    if not candidate_spaces_path:
        limitations.append(
            "No candidate-spaces dataset supplied: no planting zones are asserted. "
            "A boundary polygon does not prove land is available."
        )
    if not buildings_path:
        limitations.append("No building-footprint layer supplied; buildings cannot be excluded.")
    if not existing_green_path:
        limitations.append("No existing-vegetation layer supplied; existing green cover cannot be excluded.")
    if not road_areas_path:
        limitations.append("No road-carriageway polygon layer supplied; road surfaces cannot be excluded geometrically.")
    if not soil_path:
        limitations.append("No soil layer supplied; soil compatibility is unknown.")
    if not roads:
        limitations.append("No road point dataset supplied; road context is unavailable.")

    candidates = _load_polygon_layer(candidate_spaces_path, "candidate space") if candidate_spaces_path else []
    results = []
    for index, (candidate, props) in enumerate(candidates, start=1):
        clipped = candidate.intersection(boundary)
        if exclusions is not None and not clipped.is_empty:
            clipped = clipped.difference(exclusions)
        if clipped.is_empty or clipped.geom_type not in ("Polygon", "MultiPolygon") or clipped.area <= 0:
            continue
        clipped = _polygonal(clipped, f"candidate space {index}")
        if clipped.is_empty or clipped.area <= 0:
            continue

        site, soil_composition = _site_for_zone(
            clipped, props, roads, industry, soil_rows
        )
        allowed_types = species_db.meta.get("site_types", {})
        if allowed_types and site.site_type not in allowed_types:
            limitations.append(
                f"Candidate {index} has unrecognized site_type {site.site_type!r}; "
                "using vacant_public_land."
            )
            site.site_type = "vacant_public_land" if "vacant_public_land" in allowed_types else next(iter(allowed_types))

        ranked = recommender.recommend(
            site, top=top, sheltered=sheltered, wires=wires, tree_only=True
        )
        zone_wgs84 = transform(TO_WGS84, clipped)
        results.append({
            "zone_id": f"ZONE-{index:03d}",
            "geometry": mapping(zone_wgs84),
            "area_m2": round(clipped.area, 2),
            "site_type": site.site_type,
            "source_properties": props,
            "soil_composition": soil_composition,
            "recommended_trees": ranked["recommendations"],
            "eligible_tree_count": ranked["eligible_count"],
            "rejected": ranked["rejected"],
            "site_context": {
                "latitude": site.latitude,
                "longitude": site.longitude,
                "road_distance_m": site.road_distance_m,
                "industry_score": site.industry_score,
                "notes": site.notes,
            },
            "data_confidence": {
                "status": "provisional",
                "limitations": [
                    "Candidate polygons are only as reliable as their source dataset.",
                    "Dominant soil class is used by the current species scorer; full soil proportions are reported separately.",
                    "No tree-spacing, utility-clearance or field-verification data are inferred.",
                ],
            },
        })

    return {
        "analysis_type": "polygon_based_candidate_zone_analysis",
        "source_crs": SOURCE_CRS,
        "analysis_crs": METRIC_CRS,
        "boundary_area_m2": round(boundary.area, 2),
        "candidate_zone_count": len(results),
        "candidate_zones": results,
        "limitations": sorted(set(limitations)),
        "important_note": (
            "Candidate zones are not certified plantable sites. Confirm land ownership, "
            "utilities, access, setbacks, soil at planting pits and field conditions before planting."
        ),
    }
