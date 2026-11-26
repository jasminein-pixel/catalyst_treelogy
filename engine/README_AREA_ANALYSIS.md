# Polygon-based area analysis

The existing point commands (check, recommend, plan) remain available.

## Install GIS dependencies

From the repository root:

```bash
python -m pip install -r engine/requirements-gis.txt
```

## Input requirements

- --boundary: one GeoJSON Polygon or MultiPolygon defining the selected area.
- --candidate-spaces: GeoJSON Polygon/MultiPolygon features representing independently mapped potential planting spaces. Each feature may include a site_type property matching metadata.site_types in SpeciesData.json.
- --soil: optional soil FeatureCollection. Each feature needs soil_name and soil_class.
- --buildings: optional building-footprint polygons subtracted from candidate spaces.
- --existing-green: optional existing-vegetation polygons subtracted from candidate spaces.
- --road-areas: optional road-carriageway polygons subtracted from candidate spaces.
- --roads and --industry: optional existing point datasets used for contextual site scoring.

GeoJSON is assumed to use WGS84 longitude/latitude (EPSG:4326). Metric operations use UTM Zone 45N (EPSG:32645).

## Example

Run from the repository root:

```bash
python engine/engine.py analyze-area \
  --species data/SpeciesData.json \
  --boundary data/selected_area.geojson \
  --candidate-spaces data/potential_planting_spaces.geojson \
  --soil data/ringroad_soil_polygons.geojson \
  --buildings data/building_footprints.geojson \
  --existing-green data/existing_green.geojson \
  --road-areas data/road_carriageways.geojson \
  --roads data/roads.json \
  --industry data/industry.json \
  --top 5 \
  --output area_recommendations.json
```

All exclusion layers are optional. If a layer is omitted, the report states that the corresponding feature could not be excluded. If --candidate-spaces is omitted, the report intentionally contains zero candidate planting zones: the selected boundary alone is not evidence that land is available.

## Output and limitations

Each candidate zone includes its clipped geometry, area in square metres, site type, soil class proportions, tree-only recommendations, scores, reasons, flags, and provisional confidence/limitations.

The current recommender uses the dominant mapped soil class when scoring a zone. Full soil proportions are reported separately; this is not yet a proportion-weighted soil score. Tree species are selected using the growth_form field in SpeciesData.json. Missing or non-tree growth forms are excluded from tree-only results.

Candidate polygons still require field verification for land ownership, utilities, planting-pit conditions, clearances, access, and actual suitability. The current road/industry point inputs provide context only; they do not define roadside planting strips or measure pollution.
