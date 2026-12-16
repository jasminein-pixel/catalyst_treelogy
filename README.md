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

The engine reads its data files through `engine/Paths.txt`. On this branch, the engine uses `data/Valley Data/`, `data/SpeciesData.json` and `data/Plant Images/`.

| File | Contents |
|---|---|
| `data/SpeciesData.json` | Species database with 59 species. Top-level keys: `metadata`, `sources`, `species`, `excluded_or_restricted_species` and `planting_templates`. A species record has an id like `KTM-SP-001`, scientific and common names, `scores_0to1`, `site_suitability` for the 13 site types, `water_sun_soil`, `risks_and_nuisances`, `planting_spec` and `labour_and_cost`. |
| `data/Valley Data/valley.txt` | Valley boundary, as `[longitude, latitude]` points. |
| `data/Valley Data/Valley_points.json` | 1498 industrial and pollution sources in `places`. Each has a `category` (10 categories, for example `brick kiln`, `chimney` and `fuel station`), `latitude` and `longitude`. |
| `data/Valley Data/Valley_roads.json` | 10243 road points in `points`. Each has `road_name`, `road_tier` (`trunk`, `primary`, `secondary` or `tertiary`), `tier_level`, `latitude` and `longitude`. |
| `data/Valley Data/Valley_receptors.json` | 3612 sensitive places in `places` (schools, hospitals, clinics, colleges, kindergartens and universities). Each has `category`, `latitude` and `longitude`. |
| `data/Valley Data/valleysoil.json` | Soil map in `polygons` (4 entries). Each has `soil_name`, `soil_class` and a GeoJSON `geometry` (Polygon or MultiPolygon). |
| `data/Ring Road Data/` | The same kind of data for the Ring Road: `ringRoad.txt`, `ringroad_roads.json`, `RingroadIndustryData.json` and `ringRoadsoil.json`. The engine does not read these files on this branch. |
| `data/Plant Images/` | 55 photos for 55 of the 59 species. See [Plant images](#plant-images). |

`excluded_or_restricted_species` has 13 entries: 10 with `exclusion_type` `hard_exclude_invasive_or_legal` and 3 with `soft_exclude_performance_or_health`. These 13 species are not in the `species` list.

To check that the files load, start the server and open `http://localhost:8000/api/options`. It returns `species_count` (59) and `species_with_image` (55).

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

`server.py` matches images to species. The engine itself adds no image fields. The server adds `image_url` and `image_path` to each recommendation and to each item in `palette`.

The server reads only the files directly inside `data/Plant Images/`. It does not look in subfolders.

Supported extensions: `.jpg`, `.jpeg`, `.jfif`, `.png`, `.webp`, `.gif`, `.avif`, `.bmp`, `.svg`.

A species gets an image only when the file name without its extension equals its **full scientific name** after normalisation. Normalisation does this:

- it uses lowercase letters
- it removes accents
- it replaces each run of characters other than letters and numbers with one space
- it trims spaces from both ends

So all of these files match *Ficus religiosa*:

```
Ficus religiosa.jpg
ficus_religiosa.png
Ficus-religiosa.jpg
```

These files match nothing:

- `Ficus.jpg` (genus only)
- `ficus_religiosa_2.png` (the trailing ` 2` stays after normalisation)
- `Ficus religiosa/leaf.webp` (subfolders are not read)
- `KTM-SP-001.jpg` (ids are not used)

When two files share the same normalised name, the first file in sorted order wins. When no file matches, `image_url` and `image_path` are `null`.

On this branch, the folder has 55 files and they match 55 of the 59 species. The four species with no image are *Magnolia kisopa*, *Hedera nepalensis*, *Dendrocalamus hamiltonii* and *Bambusa nutans*.

The server serves the folder at `/plant-images/<file>`, so an `image_url` such as `/plant-images/Nerium_oleander.jpg` works directly in an `<img src>`.

To see how many species have an image, open `http://localhost:8000/api/options` and read `species_count` and `species_with_image`.

## Command line

On this branch, the engine has no command-line tool with options. You can run the demo scripts or call the engine from Python.

From the `engine/` folder, these scripts each run a demo with a sample polygon:

```bash
cd engine
python recommend.py        # prints a ranked species list
python exposureScore.py    # prints the exposure scores as JSON
python checkBoundary.py    # checks three sample polygons against the valley boundary
```

`python checkBoundary.py [path]` reads the boundary from the path you give. Without a path, it reads the boundary named in `engine/Paths.txt`.

To call the engine from Python, run this from the `engine/` folder:

```python
from recommend import Recommender

rec = Recommender(paths_file="Paths.txt")
result = rec.recommend(
    [[85.314, 27.704], [85.319, 27.704], [85.319, 27.708], [85.314, 27.708]],
    site_type="roadside_strip",
    goal="dust",
    top_n=5,
)
for item in result["recommendations"]:
    print(item["rank"], item["scientific_name"], item["score"])
```

The polygon is a list of `[longitude, latitude]` pairs. Results come from `Engine.score_polygon` in `engine/exposureScore.py`.

`Recommender.recommend` takes these arguments:

| Argument | Meaning |
|---|---|
| `polygon` | List of `[longitude, latitude]` pairs |
| `site_type` | One of the 13 site types, for example `roadside_strip`, `median`, `park_open_space` or `school_ground`. `None` (default) skips the site-type factor. |
| `goal` | `balanced` (default), `dust`, `shade`, `biodiversity` or `low_maintenance` |
| `top_n` | Most recommendations to return (default `10`) |
| `water_available` | `True`, `False` or `None`. `False` lowers the score of species that need more water. |
| `overhead_wires` | `True` removes species that are not wire-compatible. |
| `street_canyon` | `True` applies the street-canyon factor. |

The function returns a dict. When the polygon is outside the valley, the dict has an `error` key and a `site` key. Otherwise it has `site`, `weights_used`, `recommendations`, `palette`, `template`, `excluded`, `inputs_used`, `inputs_missing` and `note`.

## Web API

Run from the repository root:

```bash
python server.py
```

The server listens on `http://localhost:8000`. You can also start it with `uvicorn server:app --port 8000`.

Interactive documentation is at `http://localhost:8000/api/docs`. The schema is at `http://localhost:8000/api/openapi.json`.

| Method and path | Purpose |
|---|---|
| `GET /`, `GET /index.html` | Home page |
| `GET /dashboard.html` | Map dashboard |
| `GET /style.css`, `/logo.png`, `/logo1.png`, `/ktm.mp4` | Files used by the pages |
| `GET /plant-images/<file>` | Plant image files from `data/Plant Images/` |
| `GET /api/options` | Site types with descriptions, goals, `min_score_default` (`0.4`), `point_square_m` (`30`), `species_count` (`59`) and `species_with_image` (`55`) |
| `POST /api/recommend` | Recommendations for one GeoJSON selection |
| `GET /api/debug/sources?lon=&lat=&size_m=` | Helper for one square, not shown in the docs. `size_m` is 50 to 5000 (default `1500`). It lists the industrial, traffic and receptor points around the spot. |

Only the frontend files in the server's list are served. Other files in the repo, including `engine/` and the rest of `data/`, are not served.

### `POST /api/recommend`

The request body has one required field, `geometry`, and these optional fields:

| Field | Type | Default | Meaning |
|---|---|---|---|
| `geometry` | GeoJSON object | none | A `Point`, `Polygon` or `MultiPolygon`, or a `Feature` that contains one. Coordinates are `[longitude, latitude]`. |
| `site_type` | string | none | A site type id from `/api/options`. Without it, the site-type factor is skipped. |
| `goal` | string | `balanced` | `balanced`, `dust`, `shade`, `biodiversity` or `low_maintenance` |
| `water_available` | boolean | none | `false` lowers the score of species with a higher water need |
| `overhead_wires` | boolean | none | `true` applies the overhead-wire rules |
| `street_canyon` | boolean | none | `true` applies the street-canyon factor |
| `top_n` | integer 1 to 500 | none (no cap) | Most recommendations per part |
| `min_score` | number 0 to 1 | `0.4` | Recommendations below this score are removed |

How the server reads the selection:

- A `Point` is analysed as a 30 m × 30 m square around the point. `warnings` says so.
- A `Polygon` uses its outer ring only. Holes are ignored, with a warning.
- A `MultiPolygon` gives one result per part, for up to 50 parts. A ring can have up to 5000 vertices.
- For each part, the server asks the engine for all species, then keeps the species with `score` at or above `min_score`, then limits the list to `top_n`. It also adds `image_url` and `image_path` to each recommendation and to each item in `palette`.

Example request:

```json
{
  "geometry": {
    "type": "Polygon",
    "coordinates": [[[85.314, 27.704], [85.316, 27.704], [85.316, 27.706], [85.314, 27.706], [85.314, 27.704]]]
  },
  "site_type": "roadside_strip",
  "goal": "dust",
  "min_score": 0.5,
  "top_n": 3
}
```

The answer is `{"results": [...]}` with one entry per part. An example entry for this request, with some fields shortened:

```json
{
  "component": 0,
  "input_kind": "polygon",
  "warnings": [],
  "site": {
    "boundary": {"status": "inside", "score": 1.0},
    "scores": {"industrial": 0.744, "traffic": 1.0, "receptor": 0.302, "pollution_load": 0.872},
    "soil": {"dominant": "clay loam", "shares": {"clay loam": 1.0}},
    "area_m2": 43589,
    "min_width_m": 197,
    "site_type": "roadside_strip",
    "goal": "dust"
  },
  "filter": {"min_score": 0.5, "top_n": 3, "eligible": 49, "at_or_above_min_score": 16, "returned": 3}
}
```

Each recommendation has `id`, `scientific_name`, `common_name`, `nepali_name`, `growth_form`, `layer`, `tier`, `score`, `base_score`, `factors`, `reasons`, `cautions`, `planting`, `rank`, `image_url` and `image_path`. For the request above, the first recommendation is *Nerium oleander* with score `0.794` and `image_url` `/plant-images/Nerium_oleander.jpg`.

Other keys in an entry: `weights_used`, `recommendations`, `palette`, `template`, `excluded`, `inputs_used`, `inputs_missing`, `note` and `sources`. `sources` holds the industrial, traffic and receptor points that the dashboard draws on the map. `analysed_ring` holds the ring that the server analysed.

When a part is outside the valley, its entry has `error` and `site` instead of the recommendations. A missing `geometry`, an unsupported type such as `LineString`, an unknown `site_type` or `goal`, a bad coordinate, or a polygon with fewer than 3 distinct points returns HTTP 422.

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

| Where | What it sets |
|---|---|
| `engine/Paths.txt` | Paths to the boundary, industrial, traffic, soil, receptor and species files, and the cache file |
| `engine/recommend.py`, `CONFIG` | Score weights, goals, risk and soil weight for the recommender |
| `engine/exposureScore.py`, `CONFIG` | Exposure ranges, sample sizes and soil rules |
| `server.py` constants at the top | Server limits and the default minimum score |

`engine/recommend.py`, `CONFIG`:

| Key | Default | Meaning |
|---|---|---|
| `soil_weight` | `0.3` | Largest score loss from a soil mismatch (0.3 = 30%) |
| `site_factor` | good 1.0, conditional 0.75, unrated 0.6, avoid 0.0 | Multiplier for the species' rating for the site type. `avoid` removes the species. |
| `water_factor_when_dry` | low 1.0, moderate 0.8, high 0.5 | Multiplier when `water_available` is `false` |
| `wire_factor` | yes 1.0, with_pruning 0.75, no 0.0 | Multiplier when `overhead_wires` is `true`. `no` removes the species. |
| `canyon_factor` | yes 1.0, conditional 0.75, no 0.5 | Multiplier when `street_canyon` is `true` |
| `receptor_risk_weight` | `0.6` | Size of the risk penalty from sensitive places |
| `toxic_exclude_receptor` | `0.4` | Highly toxic species are removed when the receptor score is at or above this value |
| `palette_min_ratio` | `0.75` | `palette` keeps species that score at least this share of the best score |
| `palette_layers`, `palette_canopy_count` | `canopy`, `hedge`, `shrub`, `ground`, `climber`; 2 canopy species | Shape of the mixed planting list |
| `goals` | `balanced`, `dust`, `shade`, `biodiversity`, `low_maintenance` | Score weight changes for each goal |
| `pollution_boosts`, `pollution_relaxes` | dust, pollution tolerance, winter foliage; ecological value, low maintenance, water efficiency | Components that go up or down with pollution |

`engine/exposureScore.py`, `CONFIG`:

| Key | Default | Meaning |
|---|---|---|
| `decay_power` | `2` | How fast a source's effect falls with distance |
| `scale_percentile` | `95` | The valley value that maps to a score of 1.0 |
| `reference_spacing_m` | `250` | Grid spacing for the valley-wide baseline |
| `sample_step_m`, `max_samples` | `30`, `400` | Spacing and most sample points in a polygon |
| `industrial` | cut-off 1000 m, `dedupe_m` 50 | Reach of industrial sources, and the distance at which a chimney near a kiln or factory is merged |
| `traffic` | cut-off 200 m | Reach of road points |
| `receptor` | cut-off 300 m | Reach of sensitive places |
| `pollution_load_weights` | industrial 0.5, traffic 0.5 | How industrial and traffic scores mix into `pollution_load` |
| `soil.max_samples` | `80` | Most soil lookups per polygon |
| `soil.aliases`, `soil.similarity_overrides`, `soil.zero_similarity_distance` | — | How soil names map to the 12 USDA texture classes, and how similar two soils are |

`server.py`:

| Constant | Default | Meaning |
|---|---|---|
| `POINT_SQUARE_M` | `30.0` | Side of the square used for a `Point` |
| `MIN_SCORE_DEFAULT` | `0.4` | Default `min_score` for `POST /api/recommend` |
| `MAX_PARTS` | `50` | Most parts in a `MultiPolygon` |
| `MAX_VERTICES` | `5000` | Most vertices in a ring |
| `SOURCE_LIMIT` | `300` | Most source points returned per layer in `sources` |

Data paths:

- `engine/Paths.txt` is the path file. Relative paths in it are read from the folder that holds the file.
- `server.py` always uses `engine/Paths.txt`. It reads no environment variables.
- The engine reads one environment variable: `GREENPRINT_PATHS`. It names a paths file to use instead of the default.
- `checkBoundary.load_paths` looks for lowercase `paths.txt` next to the script when no path file is given. The file in this repo is `Paths.txt`. The engine scripts work on macOS and Windows, where file names ignore case. On Linux, set `GREENPRINT_PATHS=engine/Paths.txt` or pass the paths file to `Recommender(paths_file=...)`.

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
