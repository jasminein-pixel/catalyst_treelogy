# GreenPrint KTM

A planting recommendation engine for the Kathmandu Valley. Given a location, a road segment or a selected area, it recommends tree, shrub and groundcover species that suit the site, ranks them, and explains each score. Every recommendation comes with a photo of the species when one is available.

GreenPrint KTM is built around a curated species database (`data/SpeciesData.json`) and a rule-based scoring engine. It does not guess: species that fail a safety or suitability rule are removed, and anything the data does not state is reported as unknown instead of being assumed.

---

## Team

GreenPrint KTM was built by three people for a hackathon:

- **Jasmine Shrestha** ([@jasminein-pixel](https://github.com/jasminein-pixel))
- **Rahul Shrestha** ([@arkybruh7](https://github.com/arkybruh7))
- **Kreetika Shrestha** ([@kriitikat](https://github.com/kriitikat))

This repository is a public copy. The original project is kept at `sunwaycatalyst/catalyst_treelogy`.

---

## Contents

1. [What it does](#what-it-does)
2. [Repository layout](#repository-layout)
3. [Installation](#installation)
4. [Data files](#data-files)
5. [How the engine works](#how-the-engine-works)
6. [Soil analysis](#soil-analysis)
7. [Plant images](#plant-images)
8. [Command line](#command-line)
9. [Web API](#web-api)
10. [What a recommendation looks like](#what-a-recommendation-looks-like)
11. [Configuration](#configuration)
12. [Tests](#tests)
13. [Limitations and assumptions](#limitations-and-assumptions)

---

## What it does

- **Recommends species for any number of locations.** The user picks as many points as they want, or draws road lines and areas, and gets recommendations for each selection.
- **Filters unsafe or unsuitable species.** Species with a poor rating for the site type, high or unknown invasiveness, frost tenderness, poor street-canyon or overhead-wire fit are excluded.
- **Scores the rest from 0 to 1.** Only species scoring at least `0.60` are shown by default. The threshold is configurable.
- **Analyses soil across the whole selection.** Polygons and road lines are intersected with the soil map, so a site crossing several soils is scored against all of them, in proportion.
- **Shows an image for each species** when a matching file exists in `Data/Plant Images`. If there is no exact match, the image is `null`. It never shows a different plant's image.
- **Explains itself.** Each recommendation lists its reasons, safety flags, soil compatibility and exactly how soil changed the final score.
- **Plans multi-site plantings** with limits on how much of one species, genus or family can be used.

## Repository layout

```
.
├── README.md
├── requirements.txt
├── server.py                     FastAPI app: web pages, plant images and the API
├── index.html                    Home page
├── dashboard.html                Map dashboard
├── style.css                     Styles for both pages
├── logo.png, logo1.png           Site logos
├── ktm.mp4                       Video on the home page
├── app.js                        Earlier demo script, not used by the pages
├── GreenPrint KTM.pdf            Project presentation
├── data/
│   ├── SpeciesData.json          Species database
│   ├── Plant Images/             One or more photos per species
│   ├── Valley Data/              Valley boundary, roads, industry, receptors and soil
│   ├── Ring Road Data/           Ring Road boundary, roads, industry and soil
│   └── VegetationTimelapse.mp4   Video file, not used by the pages
└── engine/
    ├── recommend.py              Recommendation engine (Recommender class)
    ├── exposureScore.py          Exposure scores for a polygon (Engine class)
    ├── checkBoundary.py          Checks whether a polygon is inside the valley
    ├── Paths.txt                 Paths to the data files
    └── reference_cache.json      Valley-wide baseline cache (rebuilt when deleted)
```

`engine/Paths.txt` maps each data file to its place in `data/`. Relative paths in that file are read from the `engine/` folder.

## Installation

Requires Python 3.10 or newer.

```bash
pip install -r requirements.txt
```

| Package | Used for |
|---|---|
| fastapi, uvicorn | The web server in `server.py` |
| pydantic | Request checks in `server.py` |

`requirements.txt` also lists shapely, pyproj, numpy, requests, httpx and pytest. The code on this branch does not import them.

Start the app from the repository root:

```bash
python server.py
```

The server listens on `http://localhost:8000`. Open these pages:

| Address | Page |
|---|---|
| `http://localhost:8000/` | Home page |
| `http://localhost:8000/dashboard.html` | Map dashboard |
| `http://localhost:8000/api/docs` | API test page |

The server needs `engine/Paths.txt` and the data files in `data/`. It stops with an error when `engine/Paths.txt` is missing.

## Data files

| File | Contents |
|---|---|
| `SpeciesData.json` | Species records (ids like `KTM-SP-001`) with scores, site suitability, risks, soil preference and labour data. Records with `KTM-EX-` ids are excluded species and are never loaded. |
| `roads.json` | Road points with `road_name`, `road_tier`, `tier_level`, `latitude`, `longitude`. |
| `industry.json` | Places with a `category` (chimney, factory, fuel station and so on) and coordinates. |
| `ringroad_soil_polygons.geojson` | GeoJSON features whose properties include `soil_name` and `soil_class`, with Polygon or MultiPolygon geometry. |
| `Plant Images/` | Image files named after the species. See [Plant images](#plant-images). |

Check the species file at any time:

```bash
python engine/engine.py check --species data/SpeciesData.json
```

## How the engine works

For each site the engine decides what kind of place it is, then tests and scores every species.

### 1. Describe the site

- **Road exposure.** The nearest road point sets a traffic exposure by road tier (motorway and trunk 1.0 down to living street 0.15). Exposure fades to zero at 200 m from the road.
- **Industrial exposure.** Nearby sources add exposure by category and distance (for example a chimney counts fully within 500 m and fades with distance).
- **Site type.** If the user does not give one, it is inferred: within 30 m of a road it is a roadside strip or narrow street, near an industrial source an industrial buffer, otherwise vacant public land. Inferred types are noted so they can be confirmed on site.
- **Ring Road.** Sites on the Ring Road are flagged.

### 2. Reject unsuitable species

A species is dropped, with the reason counted, when:

- its rating for the site type is not `good` or `conditional`
- its invasiveness is `high` or `unknown`
- it is frost tender or unknown for frost, unless the site is sheltered
- it is a narrow street and street-canyon suitability is `no` or unknown
- overhead wires are present and the species is not wire-compatible

### 3. Score the rest

The base score is a weighted average of the species' component scores (dust function, winter foliage, pollution tolerance, low maintenance, water efficiency, safety, ecological value, site versatility). The weights come from the database. Air-quality components count up to double on sites with high exposure.

The base score is then multiplied by:

| Factor | Effect |
|---|---|
| Climate fit | high 1.0, moderate 0.9, marginal 0.7 |
| Evidence confidence | high 1.0, medium 0.92, low 0.85 |
| Conditional site rating | 0.75 |
| Conditional street-canyon suitability | 0.85 |
| Soil compatibility | `1 − soil weight × share of the site on mismatching soil` |

Results are sorted best first. Only species at or above the minimum score are returned.

### 4. Plan many sites

`plan` gives each site one species, giving the most exposed sites first pick. Species repeat only within limits: at most 10% of sites per species, 20% per genus and 30% per family.

### 5. Cost

Each species gets a five-year labour estimate per planting unit from the database's labour model at the private minimum wage.

## Soil analysis

`engine/soil_geometry.py` intersects the user's selection with the soil polygons.

| Selection | What is reported |
|---|---|
| Point | The soil it falls in, or unknown |
| Road (LineString, MultiLineString) | Metres of road on each soil, and the percentage of the total and of the covered length |
| Area (Polygon, MultiPolygon) | Square metres on each soil, and the percentage of the selected area |

- Areas and lengths are measured in UTM zone 45N (EPSG:32645), which covers Kathmandu, so results are in real metres.
- Holes in polygons and the separate parts of MultiPolygons are preserved.
- Overlapping soil polygons are never counted twice.
- Coverage is reported as `full`, `partial` or `none`, with the missing percentage. Unmapped parts are treated as unknown soil, not assumed.

### Soil compatibility

The species' `soil_preference` text is compared with **every** mapped soil on the site, and each is classed as:

- **match**: the species lists or tolerates that soil
- **mismatch**: the soil is not among those listed for the species
- **unknown**: the text does not say, or that part of the site has no soil data

The species as a whole is `match`, `partial`, `mismatch` or `unknown`. Only the mismatching share lowers the score:

```
final score = score before soil × (1 − soil weight × mismatch share)
```

With the default soil weight of `0.10`, a site entirely on a mismatching soil loses 10%. Each recommendation includes `score_without_soil`, `score_factor` and a plain-language `explanation`. Nothing is assumed about pH, nutrients or moisture; only soil names and the wording of the species data are used.

## Plant images

`engine/plant_images.py` indexes every image under `Data/Plant Images`, including subfolders.

Supported extensions: `.jpg`, `.jpeg`, `.jfif`, `.png`, `.webp`, `.gif`, `.avif`, `.bmp`, `.svg`.

A species gets an image only when the **full scientific name** (or its `KTM-SP-xxx` id) equals:

- the file name, or
- the name of the folder containing the file

Case, spaces, underscores, hyphens, accents and a trailing number are ignored, so all of these match *Ficus religiosa*:

```
Ficus religiosa.jpg
ficus_religiosa_2.PNG
Ficus religiosa/leaf.webp
```

A file named only `Ficus.jpg` matches nothing. The same genus is not enough. When no file matches, `image_path` is `null`.

To see which species have images and which files matched nothing:

```bash
python engine/engine.py images --species data/SpeciesData.json
```

The API serves the folder at `/plant-images`, so `image_path` values such as `/plant-images/Ficus%20religiosa.jpg` can be used straight in an `<img src>` (prefix them with the backend address).

## Command line

Run from the `engine/` folder.

```bash
# Recommendations for one point
python engine.py recommend --species ../data/SpeciesData.json \
  --roads ../data/roads.json --industry ../data/industry.json \
  --soil ../data/ringroad_soil_polygons.geojson \
  --lat 27.7414 --lon 85.3383

# Recommendations for selected areas and road lines (GeoJSON file)
python engine.py recommend ... --geometry selection.geojson

# A planting plan for many sites
python engine.py plan ... --sites sites.json

# Which species have images
python engine.py images --species ../data/SpeciesData.json
```

| Option | Meaning |
|---|---|
| `--min-score` | Minimum score to show (default 0.60) |
| `--soil-weight` | Weight of soil in the score (default 0.10, 0 turns it off) |
| `--top N` | Show at most N results (default: all above the threshold) |
| `--site-type` | Force a site type instead of inferring it |
| `--sheltered` | Allow frost-tender species |
| `--wires` | Overhead wires present |
| `--images` | Image folder (default: found automatically) |

`recommend` prints one result per selected site.

## Web API

Run from the repository root:

```bash
uvicorn backend.app:app --reload
```

Interactive documentation is at `http://localhost:8000/docs`.

### `POST /recommend`

The user chooses how many points to select. Send any number of points, and optionally road lines or areas as GeoJSON.

```json
{
  "points": [
    {"latitude": 27.7414, "longitude": 85.3384},
    {"latitude": 27.7500, "longitude": 85.3400}
  ],
  "geometries": [
    {"type": "LineString", "coordinates": [[85.3385, 27.7414], [85.3405, 27.7414]]}
  ],
  "min_score": 0.6,
  "soil_weight": 0.1
}
```

Optional fields: `site_type`, `top`, `sheltered`, `wires`.

The response is `{"results": [...]}` with one entry per selection, points first and then geometries. An empty or invalid selection returns HTTP 422.

### Static images

`GET /plant-images/<file>` serves the `Plant Images` folder.

## What a recommendation looks like

```json
{
  "id": "KTM-SP-001",
  "scientific_name": "Cinnamomum camphora",
  "common_name": "Camphor tree",
  "plant_type": "tree",
  "image_path": "/plant-images/cinnamomum_camphora_2.PNG",
  "score": 0.7174,
  "soil_compatibility": {
    "result": "partial",
    "match_pct": 75.0,
    "mismatch_pct": 0.0,
    "unknown_pct": 25.0,
    "by_soil": [{"soil_name": "Sandy loam", "percent": 50.0, "verdict": "match"}],
    "score_without_soil": 0.7174,
    "score_factor": 1.0,
    "explanation": "Soil partial: 75% match, 0% mismatch, 25% unknown. ..."
  },
  "reasons": ["rated good for vacant_public_land", "pollution tolerance 1.00"],
  "safety_flags": ["toxic: mild (Camphor oil is toxic if ingested)", "berry drop"],
  "flags": ["invasiveness low_monitor: monitor"]
}
```

A site result also contains `eligible_count`, `returned_count`, `below_min_score_count` and the reasons species were rejected.

## Configuration

Defaults live at the top of `engine/engine.py`:

| Constant | Default | Meaning |
|---|---|---|
| `MIN_SCORE` | 0.60 | Minimum score to return |
| `SOIL_WEIGHT` | 0.10 | Maximum score loss from soil mismatch |
| `ROADSIDE_M` | 30 | Distance in metres that counts as roadside |
| `CONDITIONAL_FACTOR` | 0.75 | Multiplier for conditional site ratings |
| `CANYON_FACTOR` | 0.85 | Multiplier for conditional street-canyon fit |

The API reads these environment variables:

| Variable | Purpose |
|---|---|
| `GP_DATA_DIR` | Data folder (default: `data` or `Data` in the repository) |
| `GP_IMAGES_DIR` | Image folder (default: `Plant Images` inside the data folder) |
| `GP_ROADS`, `GP_INDUSTRY`, `GP_SOIL` | Paths to the roads, industry and soil files |
| `GP_CORS` | Allowed origins, comma separated (default: any) |

## Tests

Branch `main` has no test files, so `pytest` finds nothing to run. To check the engine, run the built-in demo scripts from the `engine/` folder:

```bash
cd engine
python recommend.py        # prints a recommendation for a sample polygon
python exposureScore.py    # prints the exposure scores for a sample polygon
python checkBoundary.py    # checks three sample polygons against the valley boundary
```

To check the web server, start it with `python server.py` from the repository root, open `http://localhost:8000/api/docs`, and send a test request:

```bash
curl -X POST http://localhost:8000/api/recommend \
  -H "Content-Type: application/json" \
  -d '{"geometry": {"type": "Point", "coordinates": [85.314, 27.704]}}'
```

The answer is a JSON object with a `results` list. Each result has the site scores, the ranked species and the reasons for each score.

## Limitations and assumptions

- **Starter weights.** The scoring weights are a starter heuristic from the database and should be tuned with planners.
- **Inferred site types.** When a site type is not given, it is inferred from the nearest road point. Sparse road data can hide a closer road, so confirm the site type on the ground.
- **One lookup point per selection.** For roads and areas, road and industry exposure are measured at one representative point. The soil analysis uses the whole shape.
- **Dust capture.** Where dust capture is not measured for a species, the recommendation says so.
- **Images need exact names.** A species without an exactly named image file shows no image.
- **Draft data.** The species database is a draft; confidence levels are carried into the score and shown as flags.
