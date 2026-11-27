"""
GreenPrint KTM: check whether a user-selected polygon falls inside the valley.

    from boundary_check import check_polygon
    result = check_polygon([[85.31, 27.70], [85.32, 27.70], [85.32, 27.71], [85.31, 27.71]])
    result["status"]   # "inside" | "partial" | "outside" | "invalid"
    result["score"]    # 0.0-1.0 = share of the polygon's area that is inside the valley

Polygons are lists of [lon, lat] pairs (same order as the boundary file). No dependencies.
"""
import os
import re

EPS = 1e-12
_PAIR = re.compile(r"\[\s*(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)\s*\]")


DEFAULT_PATHS = {
    "boundary": "valley.txt",
    "industrial": "Valley_points.json",
    "traffic": "Valley_roads.json",
    "receptor": "Valley_receptors.json",
    "soil": "valleysoil.json",
    "species": "SpeciesData.json",
    "cache": "reference_cache.json",
}


def load_paths(paths_file=None):
    """
    Read data file locations from paths.txt (lines like  industrial = D:/data/Valley_points.json).

    paths.txt is looked for in this order: the paths_file argument, the GREENPRINT_PATHS environment
    variable, then a paths.txt next to this script. Names left out fall back to DEFAULT_PATHS.
    Relative paths are resolved from the folder that holds paths.txt. Returns {name: full path}.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    paths_file = paths_file or os.environ.get("GREENPRINT_PATHS") or os.path.join(here, "paths.txt")
    paths, base = dict(DEFAULT_PATHS), here
    if os.path.exists(paths_file):
        base = os.path.dirname(os.path.abspath(paths_file))
        with open(paths_file, encoding="utf-8-sig") as f:
            for n, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    raise ValueError(f"{paths_file} line {n}: expected 'name = path', got: {line}")
                key, value = (s.strip() for s in line.split("=", 1))
                key = key.lower()
                if key not in DEFAULT_PATHS:
                    raise ValueError(f"{paths_file} line {n}: unknown name '{key}'. "
                                     f"Use one of: {', '.join(DEFAULT_PATHS)}")
                paths[key] = value.strip().strip('"').strip("'")
    out = {}
    for key, value in paths.items():
        value = os.path.expandvars(os.path.expanduser(value))
        value = os.path.normpath(value.replace("\\", "/"))
        out[key] = value if os.path.isabs(value) else os.path.join(base, value)
    return out


def load_boundary(path=None):
    """Read [lon, lat] pairs from the boundary file (brackets/trailing commas are fine)."""
    path = path or load_paths()["boundary"]
    with open(path, encoding="utf-8") as f:
        pts = [(float(a), float(b)) for a, b in _PAIR.findall(f.read())]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(pts) < 3:
        raise ValueError(f"Boundary file {path} has fewer than 3 points")
    return pts


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _on_segment(p, a, b):
    if abs(_cross(a, b, p)) > EPS:
        return False
    return (min(a[0], b[0]) - EPS <= p[0] <= max(a[0], b[0]) + EPS and
            min(a[1], b[1]) - EPS <= p[1] <= max(a[1], b[1]) + EPS)


def point_in_polygon(p, poly):
    """True if p is inside poly or exactly on its edge (ray casting)."""
    n = len(poly)
    for i in range(n):
        if _on_segment(p, poly[i], poly[(i + 1) % n]):
            return True
    x, y = p
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _proper_cross(a, b, c, d):
    """True if segments ab and cd cross at a single interior point (touching doesn't count)."""
    d1, d2 = _cross(a, b, c), _cross(a, b, d)
    d3, d4 = _cross(c, d, a), _cross(c, d, b)
    return ((d1 > EPS and d2 < -EPS) or (d1 < -EPS and d2 > EPS)) and \
           ((d3 > EPS and d4 < -EPS) or (d3 < -EPS and d4 > EPS))


def _clean(polygon):
    pts = [(float(p[0]), float(p[1])) for p in polygon]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts


def _polygon_area(poly):
    a = 0.0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        a += x1 * y2 - x2 * y1
    return abs(a) / 2


def _area_fraction_exact(sel, ring):
    """Exact overlap using shapely, or None if shapely isn't installed."""
    try:
        from shapely.geometry import Polygon
    except ImportError:
        return None
    p, v = Polygon(sel), Polygon(ring)
    if not p.is_valid:
        p = p.buffer(0)
    if not v.is_valid:
        v = v.buffer(0)
    if p.area == 0:
        return 0.0
    return p.intersection(v).area / p.area


def _area_fraction_grid(sel, ring, steps=150):
    """Approximate overlap by sampling a grid of points (no dependencies, about +/-1%)."""
    xs, ys = [p[0] for p in sel], [p[1] for p in sel]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    in_sel = in_both = 0
    for i in range(steps):
        x = x0 + (i + 0.5) * (x1 - x0) / steps
        for j in range(steps):
            y = y0 + (j + 0.5) * (y1 - y0) / steps
            if point_in_polygon((x, y), sel):
                in_sel += 1
                if point_in_polygon((x, y), ring):
                    in_both += 1
    return in_both / in_sel if in_sel else 0.0


def area_fraction(sel, ring, use_shapely=True):
    """Share (0-1) of the selected polygon's area that lies inside the boundary."""
    if use_shapely:
        exact = _area_fraction_exact(sel, ring)
        if exact is not None:
            return exact, "exact (shapely)"
    return _area_fraction_grid(sel, ring), "grid estimate"


def check_polygon(polygon, boundary=None, boundary_path=None, use_shapely=True):
    """
    Returns a dict:
      status          "inside" | "partial" | "outside" | "invalid"
      score           0.0-1.0: share of the polygon's area inside the valley
                      (1.0 = fully inside, 0.5 = half inside, 0.0 = outside)
      score_method    how the score was computed
      inside          True only when the whole polygon is inside the boundary
      vertices_inside how many of the selected points are inside
      vertices_total  number of selected points
      message         short human-readable explanation
    """
    def out(status, msg, vin=0, vtot=0, score=0.0, method="n/a"):
        return {"status": status, "score": round(score, 4), "score_method": method,
                "inside": status == "inside", "vertices_inside": vin,
                "vertices_total": vtot, "message": msg}

    try:
        sel = _clean(polygon)
    except (TypeError, ValueError, IndexError):
        return out("invalid", "Polygon must be a list of [lon, lat] pairs.")
    if len(sel) < 3:
        return out("invalid", "A polygon needs at least 3 distinct points.", 0, len(sel))
    if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in sel):
        return out("invalid", "Coordinates out of range. Expected [lon, lat] (lon first).", 0, len(sel))

    ring = boundary if boundary is not None else load_boundary(boundary_path)
    ring = _clean(ring)

    n, m = len(sel), len(ring)
    flags = [point_in_polygon(p, ring) for p in sel]
    vin = sum(flags)

    # Any selected edge that properly crosses a boundary edge leaves the area.
    crossing = any(
        _proper_cross(sel[i], sel[(i + 1) % n], ring[j], ring[(j + 1) % m])
        for i in range(n) for j in range(m)
    )
    # Edge midpoints catch edges that run outside while both ends touch the boundary.
    mids_inside = all(
        point_in_polygon(((sel[i][0] + sel[(i + 1) % n][0]) / 2,
                          (sel[i][1] + sel[(i + 1) % n][1]) / 2), ring)
        for i in range(n)
    )

    if vin == n and not crossing and mids_inside:
        return out("inside", "Polygon is fully inside the valley.", vin, n, 1.0, "full containment")
    # Partial: compute how much of the area is inside. (Also covers a polygon that
    # fully surrounds the valley, where no vertex is inside.)
    if vin == 0 and not crossing and not point_in_polygon(ring[0], sel):
        return out("outside", "Polygon is outside the valley.", vin, n, 0.0, "no overlap")
    score, method = area_fraction(sel, ring, use_shapely)
    if score > 0.9999:
        return out("inside", "Polygon is fully inside the valley.", vin, n, 1.0, method)
    if score <= 0:
        return out("outside", "Polygon is outside the valley.", vin, n, 0.0, method)
    return out("partial", f"{score:.0%} of the polygon is inside the valley.", vin, n, score, method)


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else load_paths()["boundary"]
    b = load_boundary(path)
    print(f"Loaded {len(b)} boundary points")
    tests = {
        "inside":  [[85.31, 27.70], [85.32, 27.70], [85.32, 27.71], [85.31, 27.71]],
        "partial": [[85.20, 27.69], [85.23, 27.69], [85.23, 27.65], [85.20, 27.65]],
        "outside": [[85.60, 27.30], [85.61, 27.30], [85.61, 27.31], [85.60, 27.31]],
    }
    for name, poly in tests.items():
        r = check_polygon(poly, boundary=b)
        print(f"{name:8s} -> {r['status']:8s} score={r['score']}  {r['message']}")