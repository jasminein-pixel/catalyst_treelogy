"""Synthetic tests for polygon analysis. Run: python -m pytest -v test_area_analysis.py"""
import json
import tempfile
import unittest
from pathlib import Path

try:
    from shapely.geometry import Polygon
    from pyproj import Transformer
except ImportError:
    Polygon = None
    Transformer = None

import engine as e

try:
    from area_analysis import AreaInputError, analyze_area
except ImportError:
    AreaInputError = ValueError
    analyze_area = None

WEIGHTS = {"dust_function": .2, "winter_foliage": .17, "pollution_tolerance": .12,
           "low_maintenance": .09, "water_efficiency": .08, "safety": .09,
           "ecological_value": .1, "site_versatility": .15}


def tree_record():
    return {
        "id": "KTM-SP-001",
        "scientific_name": "Testus arbor",
        "common_name": "Test tree",
        "family": "Testaceae",
        "growth_form": "tree",
        "kathmandu_fit": {"climate_fit": "high"},
        "risks_and_nuisances": {
            "invasiveness": {"class": "none"},
            "frost_tolerance_class": "hardy",
            "street_canyon_suitable": "yes",
            "overhead_wire_compatible": "yes",
        },
        "site_suitability": {"by_site_type": {"roadside_strip": "good"}},
        "scores_0to1": dict.fromkeys(WEIGHTS, .7),
        "data_quality": {"overall_confidence": "high"},
        "water_sun_soil": {"soil_preference": "loam"},
    }


def shrub_record():
    record = tree_record()
    record["id"] = "KTM-SP-002"
    record["scientific_name"] = "Testus frutex"
    record["growth_form"] = "shrub"
    return record


def make_db():
    return e.SpeciesDB({
        "metadata": {
            "scoring": {"default_weights": WEIGHTS},
            "site_types": {"roadside_strip": "Roadside"},
        },
        "species": [tree_record()],
    })


@unittest.skipIf(Polygon is None or analyze_area is None, "requires shapely and pyproj")
class PolygonAnalysisTests(unittest.TestCase):
    def write_geojson(self, folder, name, geometry, properties=None, collection=False):
        feature = {"type": "Feature", "properties": properties or {},
                   "geometry": geometry}
        data = {"type": "FeatureCollection", "features": [feature]} if collection else feature
        path = Path(folder, name)
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Small synthetic WGS84 rectangle in Kathmandu.
        self.boundary = {
            "type": "Polygon",
            "coordinates": [[[85.33, 27.70], [85.34, 27.70],
                             [85.34, 27.71], [85.33, 27.71],
                             [85.33, 27.70]]],
        }
        self.boundary_path = self.write_geojson(
            self.temp.name, "boundary.geojson", self.boundary
        )
        self.candidate_path = self.write_geojson(
            self.temp.name, "candidate.geojson", self.boundary,
            {"site_type": "roadside_strip"}, collection=True
        )
        self.recommender = e.Recommender(make_db())

    def run_analysis(self, **kwargs):
        return analyze_area(
            self.boundary_path, make_db(), self.recommender,
            candidate_spaces_path=self.candidate_path, **kwargs
        )

    def test_polygon_candidate_and_tree_only_recommendation(self):
        result = self.run_analysis()
        self.assertEqual(result["candidate_zone_count"], 1)
        zone = result["candidate_zones"][0]
        self.assertGreater(zone["area_m2"], 0)
        self.assertEqual(zone["recommended_trees"][0]["scientific_name"], "Testus arbor")
        self.assertEqual(zone["eligible_tree_count"], 1)
        self.assertTrue(any("growth form" in reason for reason in zone["rejected"]))
        self.assertEqual(zone["geometry"]["type"], "Polygon")

    def test_multipolygon_boundary(self):
        multi = {
            "type": "MultiPolygon",
            "coordinates": [
                [[[85.33, 27.70], [85.335, 27.70], [85.335, 27.705],
                  [85.33, 27.705], [85.33, 27.70]]],
                [[[85.337, 27.707], [85.34, 27.707], [85.34, 27.71],
                  [85.337, 27.71], [85.337, 27.707]]],
            ],
        }
        path = self.write_geojson(self.temp.name, "multi.geojson", multi)
        result = analyze_area(
            path, make_db(), self.recommender,
            candidate_spaces_path=self.candidate_path
        )
        self.assertGreater(result["boundary_area_m2"], 0)
        self.assertGreaterEqual(result["candidate_zone_count"], 1)

    def test_soil_mixture_and_partial_coverage(self):
        soil = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"soil_name": "Loam", "soil_class": 7},
                 "geometry": {"type": "Polygon", "coordinates": [[
                     [85.33, 27.70], [85.335, 27.70], [85.335, 27.71],
                     [85.33, 27.71], [85.33, 27.70]]]}},
                {"type": "Feature", "properties": {"soil_name": "Clay loam", "soil_class": 4},
                 "geometry": {"type": "Polygon", "coordinates": [[
                     [85.335, 27.70], [85.337, 27.70], [85.337, 27.71],
                     [85.335, 27.71], [85.335, 27.70]]]}},
            ],
        }
        path = Path(self.temp.name, "soil.geojson")
        path.write_text(json.dumps(soil), encoding="utf-8")
        result = self.run_analysis(soil_path=str(path))
        composition = result["candidate_zones"][0]["soil_composition"]
        self.assertEqual(len(composition["classes"]), 2)
        self.assertGreater(composition["mapped_coverage_percent"], 0)
        self.assertLess(composition["mapped_coverage_percent"], 100)

    def test_building_polygon_is_subtracted(self):
        building = {
            "type": "Polygon",
            "coordinates": [[[85.333, 27.703], [85.337, 27.703],
                             [85.337, 27.707], [85.333, 27.707],
                             [85.333, 27.703]]],
        }
        path = self.write_geojson(self.temp.name, "building.geojson", building)
        original = self.run_analysis()["candidate_zones"][0]["area_m2"]
        reduced = self.run_analysis(buildings_path=path)["candidate_zones"][0]["area_m2"]
        self.assertLess(reduced, original)

    def test_missing_candidate_layer_does_not_claim_plantable_area(self):
        result = analyze_area(
            self.boundary_path, make_db(), self.recommender,
            candidate_spaces_path=None
        )
        self.assertEqual(result["candidate_zone_count"], 0)
        self.assertTrue(any("No candidate-spaces" in item for item in result["limitations"]))

    def test_invalid_geometry_is_repaired_or_rejected_explicitly(self):
        bowtie = {
            "type": "Polygon",
            "coordinates": [[[85.33, 27.70], [85.34, 27.71],
                             [85.34, 27.70], [85.33, 27.71],
                             [85.33, 27.70]]],
        }
        path = self.write_geojson(self.temp.name, "invalid.geojson", bowtie)
        try:
            result = analyze_area(
                path, make_db(), self.recommender,
                candidate_spaces_path=self.candidate_path
            )
            self.assertGreater(result["boundary_area_m2"], 0)
        except AreaInputError:
            self.assertTrue(True)


if __name__ == "__main__":
    unittest.main()
