"""Tests use synthetic species records: they check engine logic, not your data."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import engine as e

WEIGHTS = {"dust_function": .2, "winter_foliage": .17, "pollution_tolerance": .12,
           "low_maintenance": .09, "water_efficiency": .08, "safety": .09,
           "ecological_value": .1, "site_versatility": .15}


def species(n, rating="good", invasive="none", frost="hardy", canyon="yes", **scores):
    return {"id": f"KTM-SP-{n:03}", "scientific_name": f"Genus{n} test", "family": f"Fam{n}",
            "kathmandu_fit": {"climate_fit": "high"},
            "risks_and_nuisances": {"invasiveness": {"class": invasive},
                                    "frost_tolerance_class": frost,
                                    "street_canyon_suitable": canyon,
                                    "overhead_wire_compatible": "no"},
            "site_suitability": {"by_site_type": {"roadside_strip": rating,
                                                  "narrow_street": rating}},
            "scores_0to1": {**dict.fromkeys(WEIGHTS, .5), **scores},
            "data_quality": {"overall_confidence": "high"}}


def database(*records):
    return {"metadata": {"scoring": {"default_weights": WEIGHTS},
                         "site_types": {"roadside_strip": "", "narrow_street": ""}},
            "species": list(records),
            "excluded": [{**species(1), "id": "KTM-EX-001"}]}


ROADS = [{"road_name": "बाँसबारी सडक", "road_tier": "secondary", "tier_level": 4,
          "latitude": 27.741408, "longitude": 85.338388}]
HERE = (27.741408, 85.338388)


def site(industry=(), at=HERE, **kw):
    return e.describe_site(*at, ROADS, list(industry), **kw)


class EngineTests(unittest.TestCase):
    def rank(self, *records, where=None, **kw):
        return e.Recommender(e.SpeciesDB(database(*records))).recommend(where or site(), **kw)

    def test_site_inference(self):
        s = site()
        self.assertEqual((s.site_type, s.is_roadside, s.exposure), ("roadside_strip", True, .7))
        far = site(at=(27.76, 85.36))
        self.assertEqual((far.site_type, far.is_roadside, far.exposure), ("vacant_public_land", False, 0))

    def test_industry(self):
        chimney = {"category": "chimney", "latitude": 27.76, "longitude": 85.36}
        self.assertEqual(site([chimney], at=(27.76, 85.36)).site_type, "industrial_buffer")
        plant = {**chimney, "category": "wastewater plant"}
        self.assertEqual(site([plant], at=(27.76, 85.36)).exposure, 0)

    def test_ring_road(self):
        road = [{**ROADS[0], "road_name": "Ring Road"}]
        self.assertTrue(e.describe_site(*HERE, road, []).is_ring_road)
        self.assertFalse(site().is_ring_road)

    def test_filters_and_excluded(self):
        out = self.rank(species(1), species(2, rating="avoid"), species(3, invasive="high"),
                        species(4, frost="tender"))
        self.assertEqual([r["id"] for r in out["recommendations"]], ["KTM-SP-001"])
        self.assertEqual(sum(out["rejected"].values()), 3)

    def test_options(self):
        self.assertEqual(self.rank(species(1, frost="tender"), sheltered=True)["eligible_count"], 1)
        self.assertEqual(self.rank(species(1), wires=True)["eligible_count"], 0)
        narrow = site(site_type="narrow_street")
        self.assertEqual(self.rank(species(1, canyon="no"), where=narrow)["eligible_count"], 0)

    def test_ranking(self):
        out = self.rank(species(1, rating="conditional"), species(2))
        self.assertEqual(out["recommendations"][0]["id"], "KTM-SP-002")

    def test_exposure_favours_dust(self):
        pair = (species(1, dust_function=1, safety=0), species(2, dust_function=0, safety=1))
        score = lambda s: {r["id"]: r["score"] for r in self.rank(*pair, where=s)["recommendations"]}
        dirty, clean = score(site()), score(site(at=(27.76, 85.36), site_type="roadside_strip"))
        gap = lambda d: d["KTM-SP-001"] - d["KTM-SP-002"]
        self.assertGreater(gap(dirty), gap(clean))

    def test_flags(self):
        flags = self.rank(species(1))["recommendations"][0]["flags"]
        self.assertTrue(any("not measured" in f for f in flags))

    def test_diversity(self):
        db = e.SpeciesDB(database(*(species(n) for n in range(1, 12))))
        plan = e.Recommender(db).plan([site()] * 10)
        self.assertEqual(len({p["planting"]["id"] for p in plan}), 10)

    def test_schema_error(self):
        bad = species(1)
        del bad["scores_0to1"]
        with self.assertRaisesRegex(e.SchemaError, "scores"):
            e.SpeciesDB(database(bad))

    def test_soil_lookup(self):
        ring = lambda a, b: [[a, a], [b, a], [b, b], [a, b], [a, a]]
        areas = [({"soil_name": "Loam", "soil_class": 7}, [[ring(0, 10), ring(4, 6)]])]
        self.assertEqual(e.soil_at(2, 2, areas)["soil_class"], 7)
        self.assertIsNone(e.soil_at(5, 5, areas))
        self.assertIsNone(e.soil_at(20, 20, areas))
        self.assertIsNone(site(soil=areas).soil_name)

    def test_soil_match(self):
        for text, soil, want in (
                ("well-drained loam", "Clay loam", "match"),
                ("sandy loam", "Clay loam", "not_listed"),
                ("sandy clay loam", "Clay loam", "not_listed"),
                ("Sandy-loam to clay", "Sandy loam", "match"),
                ("tolerates most soils", "Loam", "match"),
                ("avoid heavy clay", "Clay loam", "unclear"),
                ("well drained", "Loam", "unclear"), ("", "Loam", "unclear")):
            self.assertEqual(e.soil_match(text, soil), want, (text, soil))

    def test_soil_changes_ranking(self):
        a, b = species(1), species(2)
        a["water_sun_soil"] = {"soil_preference": "sandy loam"}
        b["water_sun_soil"] = {"soil_preference": "clay loam"}
        where = site()
        where.soil_name = "Clay loam"
        out = self.rank(a, b, where=where)["recommendations"]
        self.assertEqual([r["soil_fit"] for r in out], ["match", "not_listed"])
        self.assertEqual(out[0]["id"], "KTM-SP-002")

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            files = {"species": database(species(1)), "roads": ROADS,
                     "industry": {"places": [{"category": "chimney", "latitude": 27.7, "longitude": 85.3}]},
                     "sites": [{"latitude": HERE[0], "longitude": HERE[1]}]}
            args = []
            for name, data in files.items():
                path = Path(d, name + ".json")
                path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                args += [f"--{name}", str(path)]
            for command, extra in (("check", []), ("plan", []),
                                   ("recommend", ["--lat", str(HERE[0]), "--lon", str(HERE[1])])):
                out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
                with contextlib.redirect_stdout(out):
                    self.assertEqual(e.main([command, *args, *extra]), 0, command)


if __name__ == "__main__":
    unittest.main()
