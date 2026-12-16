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

- **Serves a web app.** `server.py` serves a home page and a map dashboard. The user clicks points or draws polygons on the map.
- **Analyses each selection on its own.** The dashboard sends each point or polygon to `POST /api/recommend`. The server accepts points, polygons and multi-polygons only, not road lines. A point is analysed as a 30 m × 30 m square.
- **Reads the site.** For each selection the engine scores road traffic, industrial sources, sensitive places nearby (schools, hospitals and so on) and soil.
- **Removes some species.** A species is removed from the list when its rating for the chosen site type is `avoid`, when it is highly toxic and sensitive places are nearby, or when overhead wires are present and the species is not wire-compatible.
- **Scores the rest from 0 to 1, best first.** The server drops species below `min_score` (default `0.40`) and then keeps at most `top_n`. The dashboard asks for up to 15 species.
- **Reports the soil across the selection.** The result gives the share of each soil class on the site.
- **Shows an image for most species.** The server adds `image_url` when a matching file exists in `data/Plant Images/`. If there is no match, the fields are `null`. It never shows a different plant's image.
- **Explains itself.** Each recommendation lists its score, its base score, the factors that changed the score, reasons, cautions, planting details and the five-year labour cost from the species data.
- **Suggests a mixed planting list.** The `palette` picks the best species for each layer: canopy, hedge, shrub, ground and climber.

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

For each polygon, the engine scores the site, then tests and scores every species. The code is in `engine/exposureScore.py` (site scores) and `engine/recommend.py` (species scores).

### 1. Describe the site

- **Boundary check.** `engine/checkBoundary.py` checks the polygon against the valley boundary. A polygon fully outside the valley gives an error. For a polygon that is partly inside, the engine scores only the part inside the valley. The boundary object reports `inside`, `partial` or `outside`, the share of the polygon inside the valley, and the method (`exact (shapely)` or `grid estimate`).
- **Road exposure.** Every road point within 200 m adds `weight × (1 − distance / 200)²`. The weights are trunk 1.0, primary 0.8, secondary 0.5, tertiary 0.25 and 0.1 for other tiers.
- **Industrial exposure.** Every industrial source within 1000 m adds `weight × (1 − distance / 1000)²`. The weights are brick kiln 1.0; quarry and power plant/generator 0.9; factory/works 0.8; chimney 0.6; industrial area 0.5; wastewater plant 0.4; industrial/warehouse building and fuel station 0.3; craft/workshop 0.1. A chimney within 50 m of a brick kiln, factory/works or power plant/generator is merged into that source.
- **Sensitive places.** Every receptor within 300 m adds `weight × (1 − distance / 300)²`. The weights are school, kindergarten and hospital 1.0; college 0.7; clinic 0.6; university 0.5; other 0.5.
- **Distance.** Distance is 0 when the source or road point lies inside the polygon. Otherwise it is the distance to the nearest edge of the polygon.
- **Sampling.** The engine takes sample points across the polygon, inside the valley. The step is 30 m, or larger when needed to keep at most 400 points. A tiny polygon uses its centre point. It averages the exposure over the sample points.
- **Scale.** For each layer, the average is divided by the valley's 95th-percentile value, and the result is capped at 1.0. A score of 0 means no source in range. A score of 1.0 means the site is as exposed as the worst 5% of the valley. The valley baseline is a 250 m grid inside the boundary. It is stored in `engine/reference_cache.json` and rebuilt when the cache is missing or the config or data counts change.
- **Pollution load.** `pollution_load = 0.5 × industrial + 0.5 × traffic`.
- **Site type.** The engine does not infer a site type. When the user gives no `site_type`, the site-type factor is skipped and the result lists `site_type` in `inputs_missing`.

### 2. Remove species

The engine builds an `excluded` list, with a reason for each species it removes:

- the species is on the hard-exclude list in `SpeciesData.json` (`exclusion_type` starts with `hard_exclude`)
- its rating for the chosen site type is `avoid`
- its toxicity class is `high` and the sensitive-place score is `0.4` or more
- `overhead_wires` is `true` and the species is not wire-compatible (`overhead_wire_compatible` is `no`)

All other species go to the score step.

### 3. Score the rest

The base score is a weighted average of component scores from `SpeciesData.json`: `dust_function`, `winter_foliage`, `pollution_tolerance`, `low_maintenance`, `water_efficiency`, `safety`, `ecological_value` and `site_versatility`. There is also a `shade` component, from `ecosystem_services_1to5.shade_and_cooling`. The weights start from `metadata.scoring.default_weights`, then change for the site and the goal:

- `pollution_load` multiplies the dust, pollution tolerance and winter foliage weights by `0.6 + 0.8 × pollution_load` (0.6 to 1.4). It multiplies the ecological value, low maintenance and water efficiency weights by `1.2 − 0.4 × pollution_load` (1.2 to 0.8).
- The receptor score multiplies the `safety` weight by `1 + receptor`.
- When a `site_type` is given, the `site_versatility` weight becomes 0.
- The goal changes the weights: `balanced` does nothing; `dust` multiplies dust by 2.0, pollution tolerance by 1.3 and winter foliage by 1.3; `shade` adds 0.25 to `shade`; `biodiversity` multiplies ecological value by 2.5; `low_maintenance` multiplies low maintenance by 2.0 and water efficiency by 1.5.
- The weights are then divided by their sum.

The base score is then multiplied by these factors. Each factor that applies is kept in `factors`.

| Factor | Effect |
|---|---|
| Site rating | `good` 1.0, `conditional` 0.75, `unrated` 0.6. `avoid` removes the species. |
| Soil | Only when the soil data is present and the species' soil preference is a texture: `1 − 0.3 × (1 − soil_fit)` |
| Climate fit | `scores_0to1.climate_fit_multiplier` from the data |
| Evidence confidence | `scores_0to1.evidence_confidence_multiplier` from the data |
| Risk near sensitive places | Only when the receptor score is above 0: `1 − 0.6 × receptor × species_risk`. `species_risk` mixes toxicity, allergen and BVOC class penalties (0.5, 0.3, 0.2). |
| No irrigation | Only when `water_available` is `false`. Water need low 1.0, moderate 0.8, high 0.5. |
| Overhead wires | Only when `overhead_wires` is `true`. `yes` 1.0, `with_pruning` 0.75. `no` removes the species. |
| Street canyon | Only when `street_canyon` is `true`. `yes` 1.0, `conditional` 0.75, `no` 0.5. |
| Room for the canopy | Only when the minimum canopy spread is wider than the site. Up to twice the site width gives 0.8; more than twice gives 0.5. |

The score is rounded to 3 decimals. Species are sorted from best to worst and get a `rank`. The engine returns the first `top_n` species (default `10`).

### 4. Mixed planting list

The `palette` is a mixed planting list. Its floor is 0.75 times the best score. For each layer in the order canopy, hedge, shrub, ground and climber, the engine takes the best species on or above the floor. It takes up to 2 species for canopy and 1 for each other layer, and it uses each genus only once.

### 5. Reasons, cautions and template

Each recommendation lists three component reasons: the three components with the largest weight × score product, from the components that score 0.6 or more. Site-type and soil reasons are added after them. Cautions note a conditional or missing site rating, soil fit below 0.85, low evidence, toxicity, allergen risk, water need, overhead wires, street canyon, high BVOC emission and a mature canopy that is too wide for the site.

When a `site_type` is given, `template` gives the matching entry from `planting_templates` (`title`, `cautions`, `status`). Otherwise it is `null`.

### 6. Cost

`planting.five_year_labour_cost_npr` gives the five-year labour cost per planting unit from the species data: one value for the private minimum wage and one for public procurement. The engine does not calculate these values. It copies them from `labour_and_cost` in `SpeciesData.json`.

## Soil analysis

The engine reports soil in `Engine.score_polygon` in `engine/exposureScore.py`. There is no `soil_geometry.py` on this branch. The server accepts points, polygons and multi-polygons only, not road lines.

The soil map is `data/Valley Data/valleysoil.json`: 4 soil polygons with the classes Clay loam, Sandy clay loam, Loam and Sandy loam. The source is OpenLandMap USDA texture (250 m, modelled).

How the soil result is made:

- The engine takes up to 80 of the polygon's sample points and looks up the soil class at each point.
- A point is in a class when it is inside that soil polygon, in local metre coordinates measured from the valley centre. Holes in a soil polygon are respected. When two soil polygons overlap, the first one in the file is used.
- A sample point in a gap of the soil map gets the nearest soil class.
- The result has `dominant` (the class with the most sample points), `shares` (the share of each class, for example `{"clay loam": 1.0}`), `matched_share` (the share of sample points that fell inside a mapped soil polygon) and `source`.
- The soil result is part of `site.soil` in every API response.

### Soil compatibility

The species' `soil_preference` text from `SpeciesData.json` is turned into preferred soils with simple keyword rules, in this order:

| Text in `soil_preference` | Result |
|---|---|
| `adaptable`, `tolerates poor`, or starts with `poor` | Adaptable: no soil factor. The species gets the reason "adaptable to most soils". |
| `sandy` | `sandy loam` 1.0, `loamy sand` 0.8 |
| `clay` | `clay loam` 1.0, `clay` 0.8 |
| `alluvial`, `riparian`, `wet` or `waterlogged` | `alluvial` 1.0, `loam` 0.9 |
| `loam`, `humus` or `fertile` | `loam` 1.0 |
| Anything else | No soil factor |

Soil names map to 12 USDA texture classes. `humus` and `black soil` map to `loam`, `alluvial` to `silt loam`, `dark mud` to `clay loam` and `red soil` to `clay`.

For each site soil class, the engine takes the best `preference × similarity` over the preferred soils. It averages these values by area share to get `soil_fit`, from 0 to 1. The same soil gives 1.0. Similar textures get partial credit: the value falls with the distance between the texture classes, and an override sets `loam` to `silt loam` at 0.9.

The soil factor on the score is:

```
soil factor = 1 − 0.3 × (1 − soil_fit)
```

With the default `soil_weight` of `0.3`, a site with `soil_fit` 0 loses 30% and a site with `soil_fit` 1.0 loses nothing. When the soil factor applies, it is kept in `factors.soil`. A species with `soil_fit` 0.85 or more gets a soil reason; below 0.85 it gets a soil caution with the fit value and its `soil_preference` text. Nothing is assumed about pH, nutrients or moisture.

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

This is the first recommendation from the example request in [Web API](#web-api). The server adds `image_url` and `image_path`.

```json
{
  "id": "KTM-SP-039",
  "scientific_name": "Nerium oleander",
  "common_name": "Oleander",
  "nepali_name": "कर्बीर (Karbir)",
  "growth_form": "hedge_shrub",
  "layer": "hedge",
  "tier": "A",
  "score": 0.794,
  "base_score": 0.885,
  "factors": {
    "site": 1.0,
    "climate": 1.0,
    "evidence": 1.0,
    "receptor_risk": 0.897
  },
  "reasons": [
    "dust capture 5/5 (measured_kathmandu)",
    "foliage in Nov-Apr: full",
    "pollution tolerance high (kathmandu_measured)",
    "rated good for roadside_strip",
    "adaptable to most soils"
  ],
  "cautions": [
    "high toxicity: All parts are highly poisonous (cardiac glycosides); burning produces "
  ],
  "planting": {
    "spacing_m": {"min": 1, "max": 1.5},
    "season": "June-August (monsoon); keep watered through the first dry season (Nov-May)",
    "unit": "hedge plant in trench planting at ~0.5-1 m spacing",
    "nursery": "common",
    "five_year_labour_cost_npr": {"private_min_wage": 140, "public_procurement": 360}
  },
  "rank": 1,
  "image_url": "/plant-images/Nerium_oleander.jpg",
  "image_path": "/plant-images/Nerium_oleander.jpg"
}
```

Field notes:

- `score` is the final score. `base_score` is the weighted average before the factors. `factors` lists each factor that applied.
- `tier` comes from the species data (`recommendation.tier`). `layer` is the planting layer.
- `reasons` lists positive points. `cautions` lists warnings, such as toxicity or evidence that needs local validation.
- `planting` gives spacing, season, planting unit, nursery availability and the five-year labour cost in NPR.
- `rank` is 1 for the best species.

In the same `results` entry, `site` holds the boundary check, `scores`, `soil`, `area_m2`, `min_width_m`, `site_type` and `goal`. `excluded` lists each removed species with its reason. `palette` holds the mixed planting list, `template` holds the site-type template (or `null`), and `filter` gives the counts before and after the `min_score` and `top_n` steps.

When the engine is called directly from Python without the server, a recommendation has the same fields except `image_url` and `image_path`.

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

- **Starter weights.** The scoring weights come from `metadata.scoring.default_weights` in `SpeciesData.json`. The database calls them a starter heuristic, not a measured value. Tune them with planners and experts.
- **No site-type inference.** The engine does not guess the site type. When `site_type` is missing, the site-type factor is skipped and `site_versatility` stays in the score. Choose the site type in the dashboard or in the API request.
- **Modelled exposure.** Road, industrial and receptor scores come from point data and a fixed fall-off with distance. The scores are scaled to the valley's 95th percentile on a 250 m grid. They are a relative guide, not a measurement of air pollution at the site.
- **Sampling.** Site scores are averages over sample points, with at most 400 points for exposure and 80 for soil. Small or thin shapes get fewer points. A tiny polygon uses its centre.
- **Soil is modelled.** The soil map is a 250 m OpenLandMap texture grid with 4 soil polygons. Gaps are filled with the nearest soil class. Soil suitability comes from keyword matching on the free-text `soil_preference` field. The soil factor can lower a score by at most 30% (`soil_weight` 0.3).
- **Point and polygon limits.** The server analyses a point as a 30 m × 30 m square. It ignores holes in a polygon and keeps only the outer ring. A polygon partly outside the valley is scored only on the part inside the valley.
- **Images need exact names.** The server reads only files directly in `data/Plant Images/` and matches only the full scientific name. One image per species is shown. 4 of the 59 species have no image.
- **Draft data.** The species database is a draft. Evidence confidence lowers scores, some cautions ask for local validation, and every engine result carries the note "Ranking aid built on a draft species database and modelled site data; validate locally."
- **Labour cost is copied from data.** `five_year_labour_cost_npr` comes from `SpeciesData.json`. The engine does not calculate it.
