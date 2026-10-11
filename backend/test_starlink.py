"""Unit tests for Starlink Space Safety mTLS API integration and CCSDS CDM KVN parsing."""
import sys
import unittest
from fastapi.testclient import TestClient

import main
import starlink

TEST_KVN = """CCSDS_CDM_VERS = 1.0
COMMENT Test Conjunction Data Message
CREATION_DATE = 2026-10-10T12:00:00.000Z
ORIGINATOR = SPACEX_STARLINK
MESSAGE_FOR = OPERATOR
MESSAGE_ID = CDM-TEST-999

TCA = 2026-10-12T10:00:00.000Z
MISS_DISTANCE = 250.5 [m]
RELATIVE_SPEED = 14500.0 [m/s]
RELATIVE_POSITION_R = -50.0 [m]
RELATIVE_POSITION_T = 240.0 [m]
RELATIVE_POSITION_N = 65.0 [m]
COLLISION_PROBABILITY = 5.20e-04
COLLISION_PROBABILITY_METHOD = FOSTER-1992

// OBJECT 1 (Starlink)
OBJECT = OBJECT1
OBJECT_DESIGNATOR = 54210
OBJECT_NAME = STARLINK-4892
OBJECT_TYPE = PAYLOAD
OPERATOR_ORGANIZATION = SPACEX
MANEUVERABLE = YES
X = 6870.0 [km]
Y = -340.0 [km]
Z = 1200.0 [km]
X_DOT = 0.35 [km/s]
Y_DOT = 7.10 [km/s]
Z_DOT = 2.40 [km/s]
CR_R = 1.0e-02 [m**2]
CT_T = 2.5e-01 [m**2]
CN_N = 1.0e-02 [m**2]

// OBJECT 2 (Debris)
OBJECT = OBJECT2
OBJECT_DESIGNATOR = 49830
OBJECT_NAME = COSMOS 1408 DEB
OBJECT_TYPE = DEBRIS
OPERATOR_ORGANIZATION = UNKNOWN
MANEUVERABLE = NO
X = 6870.1 [km]
Y = -339.8 [km]
Z = 1200.1 [km]
X_DOT = -1.40 [km/s]
Y_DOT = -7.20 [km/s]
Z_DOT = -1.90 [km/s]
CR_R = 4.0e-01 [m**2]
CT_T = 9.0e+00 [m**2]
CN_N = 3.5e-01 [m**2]
"""


class TestStarlinkIntegration(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def test_kvn_parsing(self):
        parsed = starlink.parse_cdm_kvn(TEST_KVN)
        self.assertEqual(parsed["cdm_id"], "CDM-TEST-999")
        self.assertEqual(parsed["originator"], "SPACEX_STARLINK")
        self.assertAlmostEqual(parsed["miss_distance_m"], 250.5, places=1)
        self.assertAlmostEqual(parsed["miss_distance_km"], 0.2505, places=3)
        self.assertAlmostEqual(parsed["relative_speed_kms"], 14.5, places=1)
        self.assertEqual(parsed["collision_probability"], 5.2e-4)
        self.assertEqual(parsed["object1"]["name"], "STARLINK-4892")
        self.assertEqual(parsed["object1"]["norad"], 54210)
        self.assertEqual(parsed["object1"]["maneuverable"], "YES")
        self.assertEqual(parsed["object2"]["name"], "COSMOS 1408 DEB")
        self.assertEqual(parsed["object2"]["norad"], 49830)
        self.assertEqual(parsed["object2"]["object_type"], "DEBRIS")

    def test_risk_evaluation(self):
        parsed = starlink.parse_cdm_kvn(TEST_KVN)
        eval_res = starlink.evaluate_starlink_cdm(parsed)
        self.assertIn("conjunction", eval_res)
        self.assertIn("decision", eval_res)
        # Pc is 5.2e-4, which exceeds 1e-4 threshold -> GO decision
        self.assertEqual(eval_res["decision"]["decision"], "GO")
        self.assertTrue(eval_res["maneuver_possible"])

    def test_status_endpoint(self):
        resp = self.client.get("/starlink/status")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("configured", data)
        self.assertIn("base_url", data)
        self.assertIn("sample_cdms", data)
        self.assertGreater(len(data["sample_cdms"]), 0)

    def test_samples_endpoint(self):
        resp = self.client.get("/starlink/samples")
        self.assertEqual(resp.status_code, 200)
        samples = resp.json()
        self.assertEqual(len(samples), 3)
        ids = [s["id"] for s in samples]
        self.assertIn("starlink-4892-cosmos-deb", ids)
        self.assertIn("starlink-5104-oneweb", ids)
        self.assertIn("starlink-3201-cz4c-deb", ids)

    def test_get_sample_cdm(self):
        resp = self.client.get("/starlink/cdm/starlink-4892-cosmos-deb")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["source"], "sample")
        self.assertIn("parsed", data)
        self.assertIn("evaluation", data)
        self.assertAlmostEqual(data["parsed"]["collision_probability"], 3.85e-4, places=6)

    def test_get_sample_cdm_raw(self):
        resp = self.client.get("/starlink/cdm/starlink-4892-cosmos-deb/raw")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/plain", resp.headers["content-type"])
        self.assertIn("CCSDS_CDM_VERS = 1.0", resp.text)
        self.assertIn("SPACEX_STARLINK", resp.text)

    def test_parse_endpoint(self):
        resp = self.client.post("/starlink/cdm/parse", json={"raw_text": TEST_KVN})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["source"], "manual_parse")
        self.assertEqual(data["parsed"]["cdm_id"], "CDM-TEST-999")
        self.assertEqual(data["evaluation"]["decision"]["decision"], "GO")

    def test_connection_test_endpoint(self):
        resp = self.client.post("/starlink/test-connection")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("target_url", data)
        self.assertIn("connected", data)


if __name__ == "__main__":
    unittest.main()
