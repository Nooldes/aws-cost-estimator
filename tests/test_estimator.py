"""Tests that run without AWS, using a fake Price List client."""

import csv
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import estimator  # noqa: E402

FAKE_PRICES = {"t3.medium": ["0.0528"], "m5.large": ["0.12", "0.12"], "c5.xlarge": ["0.222", "0.25"]}


def product(price):
    return json.dumps({"terms": {"OnDemand": {"t": {"priceDimensions": {
        "d": {"unit": "Hrs", "pricePerUnit": {"USD": price}}}}}}})


class FakePaginator:
    def paginate(self, ServiceCode, Filters):
        itype = next(f["Value"] for f in Filters if f["Field"] == "instanceType")
        yield {"PriceList": [product(p) for p in FAKE_PRICES.get(itype, [])]}


class FakeClient:
    def __init__(self):
        self.calls = 0

    def get_paginator(self, name):
        self.calls += 1
        return FakePaginator()


def write_csv(text):
    f = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False)
    f.write(text)
    f.close()
    return f.name


class ReadInstancesTests(unittest.TestCase):
    def test_bad_rows_are_skipped_and_reported(self):
        path = write_csv("name,instance_type,count,hours_per_month\n"
                         "ok,t3.medium,2,730\n"
                         "no type,,1,730\n"
                         "zero,t3.medium,0,730\n"
                         "too many hours,t3.medium,1,900\n"
                         "text,t3.medium,two,730\n")
        rows, problems = estimator.read_instances(path)
        self.assertEqual([r.name for r in rows], ["ok"])
        self.assertEqual(len(problems), 4)

    def test_missing_column_raises(self):
        path = write_csv("name,instance_type,count\nx,t3.medium,1\n")
        with self.assertRaises(ValueError):
            estimator.read_instances(path)


class EstimateTests(unittest.TestCase):
    def rows(self):
        return [estimator.Row(2, "web", "t3.medium", 3, 730),
                estimator.Row(3, "web2", "t3.medium", 1, 100),
                estimator.Row(4, "api", "m5.large", 2, 730),
                estimator.Row(5, "batch", "c5.xlarge", 1, 200),
                estimator.Row(6, "typo", "t3.mediumm", 1, 730)]

    def test_costs_and_checks(self):
        client = FakeClient()
        results = {r.row.name: r for r in estimator.estimate(self.rows(), "ap-southeast-2", client)}
        self.assertAlmostEqual(results["web"].monthly_usd, 115.63)   # 0.0528 * 730 * 3
        self.assertAlmostEqual(results["api"].monthly_usd, 175.20)   # duplicate prices collapse
        self.assertEqual(results["api"].issues, [])
        self.assertAlmostEqual(results["batch"].hourly_usd, 0.25)    # conflicting: highest used
        self.assertIn("different prices", results["batch"].issues[0])
        self.assertIsNone(results["typo"].monthly_usd)               # unknown type flagged
        self.assertIn("no price found", results["typo"].issues[0])
        self.assertEqual(client.calls, 4)  # t3.medium looked up once, not twice

    def test_report_file(self):
        results = estimator.estimate(self.rows(), "ap-southeast-2", FakeClient())
        out = tempfile.NamedTemporaryFile(suffix=".csv", delete=False).name
        estimator.write_report(results, out)
        with open(out, newline="") as f:
            lines = list(csv.DictReader(f))
        self.assertEqual(len(lines), 5)
        self.assertEqual(lines[4]["monthly_usd"], "")


if __name__ == "__main__":
    unittest.main()
