"""
GreenPrint KTM: exposure scores for a selected polygon.

    from exposure import score_polygon
    r = score_polygon([[85.314, 27.704], [85.319, 27.704], [85.319, 27.708], [85.314, 27.708]])
    r["scores"]   # {"industrial": 0.61, "traffic": 0.88, "receptor": None, "pollution_load": 0.75}

How it works
  1. Check the polygon is inside the valley (boundary_check). Only the part inside is scored.
  2. Sample points across the polygon. At each point, every source within its cutoff adds
        weight * (1 - distance / cutoff) ** DECAY_POWER      (0 beyond the cutoff)
     Weights depend on the source category (brick kiln > fuel station) or road tier.
  3. The polygon's raw exposure is the average over its sample points (so big and small polygons
     compare fairly). The same field is computed once over the whole valley, and
        score = min(1, raw / valley's 95th-percentile exposure)
     so 1.0 means "as exposed as the worst 5% of the valley" and 0 means no source in range.

Soil: the result also has "soil" (share of each soil class under the polygon). Use
soil_fit(result["soil"]["shares"], {"loam": 1.0, "clay loam": 0.8}) to see how well the site soil matches a
species' preferred soils. Similar soils get partial credit (e.g. humus 1.0 -> alluvial 0.9), see CONFIG["soil"].

Data file locations are read from paths.txt (see paths.txt); numbers you may want to tune are in CONFIG.
"""
import bisect
import hashlib
import json
import math
import os
from collections import defaultdict

from checkBoundary import check_polygon, load_boundary, load_paths, point_in_polygon

HERE = os.path.dirname(os.path.abspath(__file__))

CONFIG = {
    "decay_power": 2,            # 1 = linear fall-off, 2 = faster fall-off near the cutoff
    "scale_percentile": 95,      # valley percentile that maps to a score of 1.0
    "reference_spacing_m": 250,  # grid used to describe the whole valley
    "sample_step_m": 30,         # spacing of sample points inside the polygon
    "max_samples": 400,

    "industrial": {
        "cutoff_m": 1000,
        "dedupe_m": 50,          # a chimney this close to a kiln/factory is the same source
        "weights": {
            "brick kiln": 1.0, "quarry": 0.9, "power plant/generator": 0.9,
            "factory/works": 0.8, "chimney": 0.6, "industrial area": 0.5,
            "wastewater plant": 0.4, "industrial/warehouse building": 0.3,
            "fuel station": 0.3, "craft/workshop": 0.1,
        },
    },
    "traffic": {
        "cutoff_m": 200,
        "weights": {"trunk": 1.0, "primary": 0.8, "secondary": 0.5, "tertiary": 0.25},
    },
    "receptor": {                # sensitive places: schools, hospitals ... (higher = more need)
        "cutoff_m": 300,
        "weights": {"school": 1.0, "kindergarten": 1.0, "hospital": 1.0,
                    "clinic": 0.6, "college": 0.7, "university": 0.5},
    },
    # how industrial and traffic combine into one pollution_load number
    "pollution_load_weights": {"industrial": 0.5, "traffic": 0.5},

    "soil": {
        # local names -> the USDA texture class they are closest to (my guesses, edit freely)
        "aliases": {"humus": "loam", "black soil": "loam", "alluvial": "silt loam",
                    "dark mud": "clay loam", "red soil": "clay"},
        # hand-set similarity between two soils, overrides the automatic value: (soil A, soil B, 0-1)
        "similarity_overrides": [("loam", "silt loam", 0.9)],   # i.e. humus 1.0 -> alluvial 0.9
        # automatic similarity = 1 - texture distance / this (sand/silt/clay % space); 80 = unrelated
        "zero_similarity_distance": 80,
        "max_samples": 80,       # soil lookups per polygon (the soil data is 250 m, so this is plenty)
    },
}

# Approximate centre of each USDA texture class: (sand %, silt %, clay %). Used to judge how alike two soils are.
SOIL_TEXTURE = {
    "clay": (20, 20, 60), "silty clay": (6, 47, 47), "sandy clay": (52, 6, 42),
    "clay loam": (32, 34, 34), "silty clay loam": (10, 56, 34), "sandy clay loam": (60, 13, 27),
    "loam": (40, 40, 20), "silt loam": (20, 65, 15), "sandy loam": (65, 25, 10),
    "silt": (7, 87, 6), "loamy sand": (82, 12, 6), "sand": (92, 5, 3),
}


class _Layer:
    """Weighted points in local metres with a grid index for fast range queries."""

    def __init__(self, name, items, cfg, power):
        self.name, self.cutoff, self.power = name, float(cfg["cutoff_m"]), power
        self.items = items                      # (x, y, weight, category)
        self.index = defaultdict(list)
        for it in items:
            self.index[self._cell(it[0], it[1])].append(it)

    def _cell(self, x, y):
        return int(x // self.cutoff), int(y // self.cutoff)

    def _near(self, x0, y0, x1, y1):
        cx0, cy0 = self._cell(x0 - self.cutoff, y0 - self.cutoff)
        cx1, cy1 = self._cell(x1 + self.cutoff, y1 + self.cutoff)
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                yield from self.index.get((cx, cy), ())

    def field(self, x, y):
        total, R = 0.0, self.cutoff
        for sx, sy, w, _ in self._near(x, y, x, y):
            d = math.hypot(sx - x, sy - y)
            if d < R:
                total += w * (1 - d / R) ** self.power
        return total


def _dist_to_polygon(p, poly):
    """0 if p is inside poly, else distance to its nearest edge (planar metres)."""
    if point_in_polygon(p, poly):
        return 0.0
    best = float("inf")
    for i in range(len(poly)):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % len(poly)]
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        t = 0 if L2 == 0 else max(0, min(1, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
        best = min(best, math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy)))
    return best


def _ray(x, y, ring):
    """Plain ray-casting point-in-ring test (no edge handling, fast)."""
    inside, j = False, len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


class Engine:
    def __init__(self, config=None, paths_file=None):
        self.cfg = config or CONFIG
        self.paths = load_paths(paths_file)     # file locations come from paths.txt
        self.ring = load_boundary(self.paths["boundary"])
        lon0 = sum(p[0] for p in self.ring) / len(self.ring)
        lat0 = sum(p[1] for p in self.ring) / len(self.ring)
        self._lon0, self._lat0 = lon0, lat0
        self._kx, self._ky = 111320 * math.cos(math.radians(lat0)), 110540
        self.ring_m = [self.to_m(*p) for p in self.ring]

        power = self.cfg["decay_power"]
        self.layers = {}
        self.layers["industrial"] = _Layer("industrial", self._industrial_items(), self.cfg["industrial"], power)
        self.layers["traffic"] = _Layer("traffic", self._traffic_items(), self.cfg["traffic"], power)
        rec = self._receptor_items()
        if rec is not None:
            self.layers["receptor"] = _Layer("receptor", rec, self.cfg["receptor"], power)
        self.soil = self._load_soil()
        self.reference = self._load_reference()

    # ---------- geometry ----------
    def to_m(self, lon, lat):
        return (lon - self._lon0) * self._kx, (lat - self._lat0) * self._ky

    # ---------- data ----------
    def _read(self, name):
        path = self.paths[name]
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def _industrial_items(self):
        data = self._read("industrial")
        if data is None:
            raise FileNotFoundError(f"industrial file not found: {self.paths['industrial']} (check paths.txt)")
        weights = self.cfg["industrial"]["weights"]
        big = [(*self.to_m(p["longitude"], p["latitude"]),) for p in data["places"]
               if p["category"] in ("brick kiln", "factory/works", "power plant/generator")]
        dd = self.cfg["industrial"]["dedupe_m"]
        items = []
        for p in data["places"]:
            cat = p["category"]
            x, y = self.to_m(p["longitude"], p["latitude"])
            if cat == "chimney" and any(math.hypot(x - bx, y - by) <= dd for bx, by in big):
                continue
            items.append((x, y, weights.get(cat, 0.2), cat))
        return items

    def _traffic_items(self):
        data = self._read("traffic")
        if data is None:
            raise FileNotFoundError(f"traffic file not found: {self.paths['traffic']} (check paths.txt)")
        weights = self.cfg["traffic"]["weights"]
        return [(*self.to_m(p["longitude"], p["latitude"]), weights.get(p["road_tier"], 0.1), p["road_tier"])
                for p in data["points"]]

    def _receptor_items(self):
        data = self._read("receptor")
        if data is None:
            return None
        weights = self.cfg["receptor"]["weights"]
        return [(*self.to_m(p["longitude"], p["latitude"]), weights.get(p["category"], 0.5), p["category"])
                for p in data["places"]]

    # ---------- whole-valley reference ----------
    def _cache_key(self):
        blob = json.dumps({k: self.cfg[k] for k in
                           ("decay_power", "reference_spacing_m", "industrial", "traffic", "receptor")},
                          sort_keys=True)
        blob += "|" + "|".join(f"{n}:{len(l.items)}" for n, l in sorted(self.layers.items()))
        return hashlib.md5(blob.encode()).hexdigest()

    def _load_reference(self):
        key = self._cache_key()
        path = self.paths["cache"]
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    cached = json.load(fh)
                if cached.get("key") == key:
                    return cached["values"]
            except (OSError, ValueError, KeyError):
                pass
        values = self._build_reference()
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"key": key, "values": values}, fh)
        except OSError:
            pass
        return values

    def _build_reference(self):
        step = self.cfg["reference_spacing_m"]
        xs = [p[0] for p in self.ring_m]
        ys = [p[1] for p in self.ring_m]
        vals = {name: [] for name in self.layers}
        y = min(ys) + step / 2
        while y < max(ys):
            x = min(xs) + step / 2
            while x < max(xs):
                if point_in_polygon((x, y), self.ring_m):
                    for name, layer in self.layers.items():
                        vals[name].append(layer.field(x, y))
                x += step
            y += step
        return {k: sorted(v) for k, v in vals.items()}

    def _scale(self, name):
        ref = self.reference[name]
        q = ref[min(len(ref) - 1, int(len(ref) * self.cfg["scale_percentile"] / 100))]
        return q if q > 0 else (ref[-1] if ref else 0.0)

    # ---------- soil ----------
    def _load_soil(self):
        data = self._read("soil")
        if data is None:
            return None
        out = []   # (class name, [polygon = [outer ring, hole rings...]], bbox)
        for feat in data["polygons"]:
            geom = feat["geometry"]
            parts = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
            polys = [[[self.to_m(lon, lat) for lon, lat in ring] for ring in part] for part in parts]
            for poly in polys:
                xs, ys = [p[0] for p in poly[0]], [p[1] for p in poly[0]]
                out.append((feat["soil_name"].strip().lower(), poly, (min(xs), min(ys), max(xs), max(ys))))
        return out

    def soil_class(self, name):
        """Normalise a soil name (handles aliases like 'humus' or 'alluvial') to a USDA texture class."""
        n = str(name).strip().lower()
        n = self.cfg["soil"]["aliases"].get(n, n)
        if n not in SOIL_TEXTURE:
            raise ValueError(f"Unknown soil '{name}'. Use one of {sorted(SOIL_TEXTURE)} or add an alias in CONFIG.")
        return n

    def soil_similarity(self, a, b):
        """0-1: 1.0 for the same soil, lower the further apart their texture is."""
        a, b = self.soil_class(a), self.soil_class(b)
        if a == b:
            return 1.0
        for x, y, v in self.cfg["soil"]["similarity_overrides"]:
            if {self.soil_class(x), self.soil_class(y)} == {a, b}:
                return float(v)
        d = math.dist(SOIL_TEXTURE[a], SOIL_TEXTURE[b])
        return max(0.0, 1 - d / self.cfg["soil"]["zero_similarity_distance"])

    def soil_fit(self, shares, preferred=None):
        """
        How well the site soil suits a species. shares = {"loam": 0.8, "clay loam": 0.2} (from the result).
        preferred = list of soils, or {soil: score}. None means adaptable (always 1.0).
        Each site soil gets the best (preference x similarity) among the preferred soils, then the
        results are averaged by area share.
        """
        if not shares:
            return None
        if not preferred:
            return 1.0
        if not isinstance(preferred, dict):
            preferred = {p: 1.0 for p in preferred}
        total = sum(sh * max(w * self.soil_similarity(c, p) for p, w in preferred.items())
                    for c, sh in shares.items())
        return round(total / sum(shares.values()), 3)

    def _soil_at(self, x, y):
        for name, poly, (x0, y0, x1, y1) in self.soil:
            if x0 <= x <= x1 and y0 <= y <= y1 and _ray(x, y, poly[0]) \
                    and not any(_ray(x, y, hole) for hole in poly[1:]):
                return name
        return None

    def _soil_nearest(self, x, y):
        best, name = float("inf"), None
        for cls, poly, _ in self.soil:
            for ring in poly:
                for px, py in ring:
                    d = (px - x) ** 2 + (py - y) ** 2
                    if d < best:
                        best, name = d, cls
        return name

    def _soil_report(self, pts):
        if self.soil is None:
            return None
        n = self.cfg["soil"]["max_samples"]
        pts = pts if len(pts) <= n else [pts[int(i * len(pts) / n)] for i in range(n)]
        counts, hit = defaultdict(int), 0
        for x, y in pts:
            c = self._soil_at(x, y)
            if c is None:                       # gap in the soil map: use the nearest soil
                c = self._soil_nearest(x, y)
            else:
                hit += 1
            counts[c] += 1
        shares = {k: round(v / len(pts), 3) for k, v in sorted(counts.items(), key=lambda kv: -kv[1])}
        return {"dominant": next(iter(shares)), "shares": shares,
                "matched_share": round(hit / len(pts), 3),
                "source": "OpenLandMap USDA texture (250 m, modelled)"}

    # ---------- scoring ----------
    def _samples(self, poly_m):
        xs, ys = [p[0] for p in poly_m], [p[1] for p in poly_m]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        step = max(self.cfg["sample_step_m"], math.sqrt(max(w * h, 1) / self.cfg["max_samples"]))
        pts = []
        y = min(ys) + step / 2
        while y < max(ys):
            x = min(xs) + step / 2
            while x < max(xs):
                if point_in_polygon((x, y), poly_m) and point_in_polygon((x, y), self.ring_m):
                    pts.append((x, y))
                x += step
            y += step
        if not pts:  # tiny polygon: fall back to its centre
            c = (sum(xs) / len(xs), sum(ys) / len(ys))
            if point_in_polygon(c, self.ring_m):
                pts = [c]
        return pts

    def _details(self, layer, poly_m):
        xs, ys = [p[0] for p in poly_m], [p[1] for p in poly_m]
        by_cat, nearest, n = defaultdict(lambda: [0, 0.0]), None, 0
        for sx, sy, w, cat in layer._near(min(xs), min(ys), max(xs), max(ys)):
            d = _dist_to_polygon((sx, sy), poly_m)
            if d < layer.cutoff:
                n += 1
                by_cat[cat][0] += 1
                by_cat[cat][1] += w * (1 - d / layer.cutoff) ** layer.power
                nearest = d if nearest is None else min(nearest, d)
        top = sorted(by_cat.items(), key=lambda kv: -kv[1][1])
        return {"sources_in_range": n,
                "nearest_m": None if nearest is None else round(nearest),
                "by_category": {k: v[0] for k, v in top}}

    def score_polygon(self, polygon):
        chk = check_polygon(polygon, boundary=self.ring)
        result = {"boundary": chk, "scores": None, "details": None}
        if chk["status"] in ("invalid", "outside"):
            return result
        poly_m = [self.to_m(float(p[0]), float(p[1])) for p in polygon]
        if poly_m[0] == poly_m[-1]:
            poly_m = poly_m[:-1]
        pts = self._samples(poly_m)
        if not pts:
            result["boundary"] = dict(chk, message="No part of the polygon could be sampled inside the valley.")
            return result

        scores, details = {}, {}
        for name, layer in self.layers.items():
            fields = [layer.field(x, y) for x, y in pts]
            mean, peak = sum(fields) / len(fields), max(fields)
            scale = self._scale(name)
            ref = self.reference[name]
            details[name] = {
                "raw_mean": round(mean, 4),
                "hotspot_score": round(min(1.0, peak / scale), 3) if scale else 0.0,
                "valley_percentile": round(bisect.bisect_right(ref, mean) / len(ref), 3),
                "cutoff_m": layer.cutoff,
                **self._details(layer, poly_m),
            }
            scores[name] = round(min(1.0, mean / scale), 3) if scale else 0.0
        if "receptor" not in self.layers:
            scores["receptor"] = None
            details["receptor"] = "No receptor data. Run get_receptors.py to create Valley_receptors.json."
        soil = self._soil_report(pts)
        pw = self.cfg["pollution_load_weights"]
        scores["pollution_load"] = round(sum(scores[k] * w for k, w in pw.items()) / sum(pw.values()), 3)
        result.update(scores=scores, details=details, soil=soil, samples=len(pts))
        return result


_default = None


def score_polygon(polygon):
    """Convenience wrapper: builds the engine once, then reuses it."""
    global _default
    if _default is None:
        _default = Engine()
    return _default.score_polygon(polygon)


def soil_fit(shares, preferred=None):
    """Convenience wrapper for Engine.soil_fit."""
    global _default
    if _default is None:
        _default = Engine()
    return _default.soil_fit(shares, preferred)


if __name__ == "__main__":
    demo = [[85.314, 27.704], [85.319, 27.704], [85.319, 27.708], [85.314, 27.708]]
    print(json.dumps(score_polygon(demo), indent=2))