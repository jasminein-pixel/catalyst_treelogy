"""
GreenPrint KTM: species recommendation for a selected polygon.

    from recommend import recommend
    r = recommend(polygon, site_type="roadside_strip", goal="dust")
    for s in r["recommendations"]:
        print(s["rank"], s["scientific_name"], s["score"], s["reasons"], s["cautions"])
    r["palette"]      # a mixed planting list, best species per layer (canopy, hedge, shrub ...)

Inputs
  polygon          list of [lon, lat] pairs
  site_type        optional: roadside_strip, median, narrow_street, footpath_pit, school_ground, hospital_ground,
                   riverbank, vacant_public_land, park_open_space, temple_ground, slope_embankment,
                   industrial_buffer, green_wall_fence
  goal             "balanced" (default), "dust", "shade", "biodiversity", "low_maintenance"
  water_available  optional True/False  (False penalises thirsty species)
  overhead_wires   optional True/False  (True removes species that are not wire-compatible)
  street_canyon    optional True/False
  Anything left out is simply not used, and is listed in result["inputs_missing"].

How a species is scored
  1. Take the species' own component scores (dust, pollution tolerance, winter foliage, safety, ...).
  2. Re-weight them for THIS site: more polluted -> dust/tolerance/foliage count more; more sensitive
     places nearby (schools, hospitals) -> safety counts more; your goal shifts the weights further.
  3. Multiply by fit factors: site type (good/conditional/avoid), soil match, climate, evidence quality,
     water, wires, street canyon, room for the mature canopy, and risk near sensitive places.
All numbers are in CONFIG. The species data is a draft, so treat the output as a ranking aid.
"""
import json
import math

from exposureScore import Engine

CONFIG = {
    # pollution (0-1) scales these up (x0.6 when clean ... x1.4 at 1.0) and the next group down
    "pollution_boosts": ["dust_function", "pollution_tolerance", "winter_foliage"],
    "pollution_relaxes": ["ecological_value", "low_maintenance", "water_efficiency"],
    "goals": {
        "balanced": {"mult": {}, "add": {}},
        "dust": {"mult": {"dust_function": 2.0, "pollution_tolerance": 1.3, "winter_foliage": 1.3}, "add": {}},
        "shade": {"mult": {}, "add": {"shade": 0.25}},
        "biodiversity": {"mult": {"ecological_value": 2.5}, "add": {}},
        "low_maintenance": {"mult": {"low_maintenance": 2.0, "water_efficiency": 1.5}, "add": {}},
    },
    "site_factor": {"good": 1.0, "conditional": 0.75, "unrated": 0.6, "avoid": 0.0},
    "soil_weight": 0.3,                 # soil factor = 1 - soil_weight * (1 - soil_fit)
    "water_factor_when_dry": {"low": 1.0, "moderate": 0.8, "high": 0.5},
    "wire_factor": {"yes": 1.0, "with_pruning": 0.75, "no": 0.0},
    "canyon_factor": {"yes": 1.0, "conditional": 0.75, "no": 0.5},
    "receptor_risk_weight": 0.6,        # risk factor = 1 - weight * receptor_score * species_risk
    "toxic_exclude_receptor": 0.4,      # highly toxic species are dropped when receptor score >= this
    "palette_min_ratio": 0.75,          # palette keeps species scoring >= this share of the best
    "palette_layers": ["canopy", "hedge", "shrub", "ground", "climber"],
    "palette_canopy_count": 2,
}


def parse_soil_pref(text):
    """Turn the free-text soil_preference into (preferred soils or None, kind)."""
    t = (text or "").lower()
    if "adaptable" in t or "tolerates poor" in t or t.startswith("poor"):
        return None, "adaptable"
    if "sandy" in t:
        return {"sandy loam": 1.0, "loamy sand": 0.8}, "texture"
    if "clay" in t:
        return {"clay loam": 1.0, "clay": 0.8}, "texture"
    if any(w in t for w in ("alluvial", "riparian", "wet", "waterlogged")):
        return {"alluvial": 1.0, "loam": 0.9}, "texture"
    if any(w in t for w in ("loam", "humus", "fertile")):
        return {"loam": 1.0}, "texture"
    return None, "unspecified"


def _min_width(poly_m):
    """Smallest width of the polygon across 36 directions (metres)."""
    best = float("inf")
    for k in range(36):
        a = math.pi * k / 36
        c, s = math.cos(a), math.sin(a)
        proj = [x * c + y * s for x, y in poly_m]
        best = min(best, max(proj) - min(proj))
    return best


def _area(poly_m):
    return abs(sum(poly_m[i][0] * poly_m[(i + 1) % len(poly_m)][1] -
                   poly_m[(i + 1) % len(poly_m)][0] * poly_m[i][1] for i in range(len(poly_m)))) / 2


class Recommender:
    def __init__(self, engine=None, config=None, paths_file=None):
        self.cfg = config or CONFIG
        self.engine = engine or Engine(paths_file=paths_file)
        with open(self.engine.paths["species"], encoding="utf-8") as f:
            data = json.load(f)
        self.meta = data["metadata"]
        self.species = data["species"]
        self.base_weights = dict(self.meta["scoring"]["default_weights"])
        self.penalties = self.meta["scoring"]["penalty_tables"]
        self.hard_excluded = {e["scientific_name"].lower() for e in data["excluded_or_restricted_species"]
                              if e["exclusion_type"].startswith("hard")}
        self.templates = {t["primary_site_type"]: t for t in data["planting_templates"]}
        self.site_types = list(self.species[0]["site_suitability"]["by_site_type"])
        self.soil_prefs = {s["id"]: parse_soil_pref(s["water_sun_soil"]["soil_preference"]) for s in self.species}

    # ---------- weights ----------
    def _weights(self, pollution, receptor, site_type, goal):
        w = dict(self.base_weights)
        w["shade"] = 0.0
        for k in self.cfg["pollution_boosts"]:
            w[k] *= 0.6 + 0.8 * pollution
        for k in self.cfg["pollution_relaxes"]:
            w[k] *= 1.2 - 0.4 * pollution
        w["safety"] *= 1 + receptor
        if site_type:
            w["site_versatility"] = 0.0     # the site type is known, so general versatility no longer matters
        g = self.cfg["goals"][goal]
        for k, m in g["mult"].items():
            w[k] *= m
        for k, v in g["add"].items():
            w[k] = w.get(k, 0) + v
        total = sum(w.values())
        return {k: v / total for k, v in w.items()}

    # ---------- risk near sensitive places ----------
    def _risk(self, sp):
        r = sp["risks_and_nuisances"]
        def norm(table, cls):
            t = self.penalties[table]
            return t.get(cls, 0) / max(t.values())
        return (0.5 * norm("toxicity", r["toxicity"]["class"]) +
                0.3 * norm("allergen", r["allergenicity"]["class"]) +
                0.2 * norm("bvoc", r["bvoc_emission"]["class"]))

    # ---------- one species ----------
    def _evaluate(self, sp, ctx):
        cfg, rk = self.cfg, sp["risks_and_nuisances"]
        sc = sp["scores_0to1"]
        name = sp["scientific_name"]
        if name.lower() in self.hard_excluded:
            return None, "On the hard-exclude list"

        comp = {k: sc[k] for k in self.base_weights}
        comp["shade"] = (sp["ecosystem_services_1to5"]["shade_and_cooling"] - 1) / 4
        base = sum(ctx["weights"][k] * comp[k] for k in comp)
        factors, cautions, reasons = {}, [], []

        # site type
        st = ctx["site_type"]
        if st:
            rating = sp["site_suitability"]["by_site_type"].get(st, "unrated")
            f = cfg["site_factor"][rating]
            if f == 0:
                return None, f"Rated 'avoid' for {st}"
            factors["site"] = f
            if rating == "good":
                reasons.append(f"rated good for {st}")
            elif rating == "conditional":
                cautions.append(f"only conditional for {st}")
            else:
                cautions.append(f"not rated for {st}")

        # soil
        prefs, kind = self.soil_prefs[sp["id"]]
        fit = self.engine.soil_fit(ctx["soil_shares"], prefs) if ctx["soil_shares"] else None
        if fit is not None and kind == "texture":
            factors["soil"] = 1 - cfg["soil_weight"] * (1 - fit)
            (reasons if fit >= 0.85 else cautions).append(
                f"soil match {fit:.2f} ({sp['water_sun_soil']['soil_preference']})")
        elif kind == "adaptable":
            reasons.append("adaptable to most soils")

        # climate and evidence
        factors["climate"] = sc["climate_fit_multiplier"]
        factors["evidence"] = sc["evidence_confidence_multiplier"]
        if sc["evidence_confidence_multiplier"] < 1:
            cautions.append("trait-based evidence, needs local validation")

        # risk near schools / hospitals
        rec = ctx["receptor"]
        if rec > 0:
            if rk["toxicity"]["class"] == "high" and rec >= cfg["toxic_exclude_receptor"]:
                return None, "Highly toxic and sensitive places are nearby"
            factors["receptor_risk"] = 1 - cfg["receptor_risk_weight"] * rec * self._risk(sp)
            if rk["toxicity"]["class"] in ("mild", "high"):
                cautions.append(f"{rk['toxicity']['class']} toxicity: {rk['toxicity']['note'][:70]}")
            if rk["allergenicity"]["class"] in ("moderate", "high"):
                cautions.append(f"{rk['allergenicity']['class']} allergen risk")

        # optional practical inputs
        if ctx["water_available"] is False:
            need = sp["water_sun_soil"]["water_need"]
            factors["water"] = cfg["water_factor_when_dry"][need]
            if need != "low":
                cautions.append(f"{need} water need, no irrigation")
        if ctx["overhead_wires"]:
            f = cfg["wire_factor"][rk["overhead_wire_compatible"]]
            if f == 0:
                return None, "Not compatible with overhead wires"
            factors["wires"] = f
            if f < 1:
                cautions.append("needs pruning under wires")
        if ctx["street_canyon"]:
            factors["canyon"] = cfg["canyon_factor"][rk["street_canyon_suitable"]]
            if factors["canyon"] < 1:
                cautions.append(f"street canyon: {rk['street_canyon_suitable']}")

        # room for the mature canopy
        spread = sp["size_and_form"]["canopy_spread_m"]
        spread_min = (spread or {}).get("min") if isinstance(spread, dict) else None
        if spread_min and ctx["width_m"]:
            ratio = spread_min / ctx["width_m"]
            if ratio > 1:
                factors["space"] = 0.8 if ratio <= 2 else 0.5
                cautions.append(f"mature canopy ~{spread_min:g} m, site is about {ctx['width_m']:.0f} m wide")

        score = base
        for f in factors.values():
            score *= f

        # reasons from the strongest weighted components
        aq = sp["air_quality_function"]
        text = {
            "dust_function": lambda: (
                f"dust capture {aq['dust_capture']['rating_1to5']}/5 ({aq['dust_capture']['basis']})"
                if aq['dust_capture']['rating_1to5'] >= aq['soil_dust_resuspension_control_1to5']
                else f"holds soil dust {aq['soil_dust_resuspension_control_1to5']}/5"),
            "pollution_tolerance": lambda: f"pollution tolerance {aq['pollution_tolerance']['rating_label']} ({aq['pollution_tolerance']['basis']})",
            "winter_foliage": lambda: f"foliage in Nov-Apr: {sp['kathmandu_fit']['winter_foliage']['foliage_cover_nov_apr']}",
            "low_maintenance": lambda: f"{sp['labour_and_cost']['maintenance_labour_class']} maintenance",
            "water_efficiency": lambda: f"{sp['water_sun_soil']['water_need']} water need",
            "ecological_value": lambda: f"origin: {sp['origin']['status'].replace('_', ' ')}",
            "safety": lambda: "low health and safety risk",
            "shade": lambda: f"shade and cooling {sp['ecosystem_services_1to5']['shade_and_cooling']}/5",
        }
        ranked = sorted(((ctx["weights"][k] * comp[k], k) for k in text if comp.get(k, 0) >= 0.6), reverse=True)
        reasons = [text[k]() for _, k in ranked[:3]] + reasons
        if rk["bvoc_emission"]["class"] == "high":
            cautions.append("high BVOC emitter: mix with other species")

        ps, lc, cn = sp["planting_spec"], sp["labour_and_cost"], sp["common_names"]
        return {
            "id": sp["id"], "scientific_name": name,
            "common_name": cn.get("english"), "nepali_name": cn.get("nepali"),
            "growth_form": sp["growth_form"], "layer": sp["planting_layer"],
            "tier": sp["recommendation"]["tier"],
            "score": round(score, 3),
            "base_score": round(base, 3),
            "factors": {k: round(v, 3) for k, v in factors.items()},
            "reasons": reasons, "cautions": cautions,
            "planting": {
                "spacing_m": ps["spacing_m"], "season": ps["planting_season_kathmandu"],
                "unit": ps["planting_unit_description"], "nursery": ps["nursery_availability_kathmandu"],
                "five_year_labour_cost_npr": lc["labour_cost_npr_five_year_per_unit"],
            },
        }, None

    # ---------- palette (mixed list) ----------
    def _palette(self, ranked):
        if not ranked:
            return []
        floor = ranked[0]["score"] * self.cfg["palette_min_ratio"]
        palette, used_genus = [], set()
        for layer in self.cfg["palette_layers"]:
            limit = self.cfg["palette_canopy_count"] if layer == "canopy" else 1
            taken = 0
            for s in ranked:
                genus = s["scientific_name"].split()[0]
                if s["layer"] == layer and s["score"] >= floor and genus not in used_genus:
                    palette.append(s)
                    used_genus.add(genus)
                    taken += 1
                    if taken == limit:
                        break
        return palette

    # ---------- main ----------
    def recommend(self, polygon, site_type=None, goal="balanced", top_n=10,
                  water_available=None, overhead_wires=None, street_canyon=None):
        if site_type is not None and site_type not in self.site_types:
            raise ValueError(f"Unknown site_type '{site_type}'. Use one of: {', '.join(self.site_types)}")
        if goal not in self.cfg["goals"]:
            raise ValueError(f"Unknown goal '{goal}'. Use one of: {', '.join(self.cfg['goals'])}")

        site = self.engine.score_polygon(polygon)
        if site["scores"] is None:
            return {"error": site["boundary"]["message"], "site": site}

        scores, soil = site["scores"], site["soil"]
        pollution = scores["pollution_load"]
        receptor = scores["receptor"] or 0.0
        poly_m = [self.engine.to_m(float(p[0]), float(p[1])) for p in polygon]
        if poly_m[0] == poly_m[-1]:
            poly_m = poly_m[:-1]
        width = _min_width(poly_m)
        ctx = {
            "weights": self._weights(pollution, receptor, site_type, goal),
            "site_type": site_type, "receptor": receptor,
            "soil_shares": soil["shares"] if soil else None,
            "water_available": water_available, "overhead_wires": overhead_wires,
            "street_canyon": street_canyon, "width_m": width,
        }

        ranked, excluded = [], []
        for sp in self.species:
            res, why = self._evaluate(sp, ctx)
            if res is None:
                excluded.append({"id": sp["id"], "scientific_name": sp["scientific_name"], "reason": why})
            else:
                ranked.append(res)
        ranked.sort(key=lambda s: -s["score"])
        for i, s in enumerate(ranked, 1):
            s["rank"] = i

        used = ["pollution (industrial + traffic)"]
        missing = []
        for label, present in (("soil", soil is not None), ("sensitive places (receptor data)", scores["receptor"] is not None),
                               ("site_type", site_type is not None), ("water_available", water_available is not None),
                               ("overhead_wires", overhead_wires is not None), ("street_canyon", street_canyon is not None)):
            (used if present else missing).append(label)

        template = self.templates.get(site_type)
        return {
            "site": {
                "boundary": site["boundary"], "scores": scores, "soil": soil,
                "area_m2": round(_area(poly_m)), "min_width_m": round(width),
                "site_type": site_type, "goal": goal,
            },
            "weights_used": {k: round(v, 3) for k, v in ctx["weights"].items() if v > 0},
            "recommendations": ranked[:top_n],
            "palette": self._palette(ranked),
            "template": None if not template else {
                "title": template["title"], "cautions": template["cautions"], "status": template["status"]},
            "excluded": excluded,
            "inputs_used": used, "inputs_missing": missing,
            "note": "Ranking aid built on a draft species database and modelled site data; validate locally.",
        }


_default = None


def recommend(polygon, **kwargs):
    """Convenience wrapper: builds the recommender once, then reuses it."""
    global _default
    if _default is None:
        _default = Recommender()
    return _default.recommend(polygon, **kwargs)


def print_report(r, n=8):
    """Readable summary of a recommend() result."""
    if "error" in r:
        print("Cannot recommend:", r["error"])
        return
    s = r["site"]
    print(f"Site: {s['area_m2']} m2, ~{s['min_width_m']} m wide, soil {s['soil']['dominant'] if s['soil'] else '?'}, "
          f"type={s['site_type']}, goal={s['goal']}")
    sc = s["scores"]
    print(f"Scores: industrial {sc['industrial']}  traffic {sc['traffic']}  receptor {sc['receptor']}  "
          f"pollution_load {sc['pollution_load']}")
    print(f"Inputs missing: {', '.join(r['inputs_missing']) or 'none'}\n")
    for x in r["recommendations"][:n]:
        print(f"{x['rank']:>2}. {x['scientific_name']} ({x['common_name']})  score {x['score']}  tier {x['tier']}  [{x['layer']}]")
        print("     + " + "; ".join(x["reasons"]))
        if x["cautions"]:
            print("     ! " + "; ".join(x["cautions"]))
    print("\nSuggested mix:", ", ".join(f"{p['scientific_name']} ({p['layer']})" for p in r["palette"]))
    print(f"Excluded: {len(r['excluded'])} species")


if __name__ == "__main__":
    demo = [[85.314, 27.704], [85.319, 27.704], [85.319, 27.708], [85.314, 27.708]]
    print_report(recommend(demo, site_type="roadside_strip", goal="dust"))