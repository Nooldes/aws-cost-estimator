"""
AWS EC2 cost estimator.

Reads a list of planned EC2 instances from a CSV, looks up each instance
type's on-demand price with the AWS Price List API, checks the data, and
writes a monthly cost report.

Usage:
    python estimator.py instances.csv
    python estimator.py instances.csv --region ap-southeast-2 --out report.csv
"""

import argparse
import csv
import json
import sys
from dataclasses import dataclass, field
from typing import List, Optional

import boto3

# The Price List API is only served from a few regions; us-east-1 is one of them.
PRICING_API_REGION = "us-east-1"

REQUIRED_COLUMNS = {"name", "instance_type", "count", "hours_per_month"}
MAX_HOURS_PER_MONTH = 744  # 31 days x 24 hours


@dataclass
class Row:
    line: int
    name: str
    instance_type: str
    count: int
    hours_per_month: float


@dataclass
class Result:
    row: Row
    hourly_usd: Optional[float] = None
    monthly_usd: Optional[float] = None
    issues: List[str] = field(default_factory=list)


# ---------- 1. Read and validate input ----------

def read_instances(path):
    """Read the input CSV. Returns (valid rows, list of input problems)."""
    rows, problems = [], []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Input is missing columns: {', '.join(sorted(missing))}")

        for line, raw in enumerate(reader, start=2):  # line 1 is the header
            name = (raw["name"] or "").strip()
            itype = (raw["instance_type"] or "").strip()
            if not itype:
                problems.append(f"line {line}: instance_type is empty, row skipped")
                continue
            try:
                count = int(raw["count"])
                hours = float(raw["hours_per_month"])
            except (TypeError, ValueError):
                problems.append(f"line {line}: count/hours_per_month must be numbers, row skipped")
                continue
            if count <= 0:
                problems.append(f"line {line}: count must be above 0, row skipped")
                continue
            if not 0 < hours <= MAX_HOURS_PER_MONTH:
                problems.append(
                    f"line {line}: hours_per_month must be between 0 and {MAX_HOURS_PER_MONTH}, row skipped"
                )
                continue
            rows.append(Row(line, name or itype, itype, count, hours))
    return rows, problems


# ---------- 2. Fetch prices from AWS ----------

def fetch_hourly_prices(client, instance_type, region):
    """Return every on-demand Linux USD hourly price AWS lists for this type and region."""
    filters = [
        {"Type": "TERM_MATCH", "Field": "instanceType", "Value": instance_type},
        {"Type": "TERM_MATCH", "Field": "regionCode", "Value": region},
        {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": "Linux"},
        {"Type": "TERM_MATCH", "Field": "tenancy", "Value": "Shared"},
        {"Type": "TERM_MATCH", "Field": "preInstalledSw", "Value": "NA"},
        {"Type": "TERM_MATCH", "Field": "capacitystatus", "Value": "Used"},
    ]
    prices = []
    paginator = client.get_paginator("get_products")
    for page in paginator.paginate(ServiceCode="AmazonEC2", Filters=filters):
        for item in page["PriceList"]:  # each item is a JSON string
            product = json.loads(item)
            for term in product.get("terms", {}).get("OnDemand", {}).values():
                for dim in term.get("priceDimensions", {}).values():
                    usd = dim.get("pricePerUnit", {}).get("USD")
                    if usd is not None and dim.get("unit") == "Hrs":
                        prices.append(float(usd))
    return prices


# ---------- 3. Check the prices and work out costs ----------

def price_row(row, prices):
    result = Result(row)
    unique = sorted(set(prices))
    if not unique:
        result.issues.append("no price found (check the instance type and region)")
        return result
    if len(unique) > 1:
        result.issues.append(f"{len(unique)} different prices found, used the highest to be safe")
    hourly = unique[-1]
    if hourly == 0:
        result.issues.append("price is $0, which is unusual for on-demand EC2")
    result.hourly_usd = hourly
    result.monthly_usd = round(hourly * row.hours_per_month * row.count, 2)
    return result


def estimate(rows, region, client=None):
    client = client or boto3.client("pricing", region_name=PRICING_API_REGION)
    cache = {}  # the same instance type is only looked up once
    results = []
    for row in rows:
        if row.instance_type not in cache:
            cache[row.instance_type] = fetch_hourly_prices(client, row.instance_type, region)
        results.append(price_row(row, cache[row.instance_type]))
    return results


# ---------- 4. Write the report ----------

def write_report(results, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["name", "instance_type", "count", "hours_per_month",
                    "hourly_usd", "monthly_usd", "issues"])
        for r in results:
            w.writerow([r.row.name, r.row.instance_type, r.row.count, r.row.hours_per_month,
                        "" if r.hourly_usd is None else f"{r.hourly_usd:.4f}",
                        "" if r.monthly_usd is None else f"{r.monthly_usd:.2f}",
                        "; ".join(r.issues)])


def print_summary(results, input_problems, region):
    priced = [r for r in results if r.monthly_usd is not None]
    total = sum(r.monthly_usd for r in priced)
    print(f"\nEC2 monthly cost estimate ({region}, on-demand Linux, USD)")
    print("-" * 60)
    for r in sorted(priced, key=lambda r: r.monthly_usd, reverse=True):
        print(f"{r.row.name:<22} {r.row.count:>3} x {r.row.instance_type:<12} ${r.monthly_usd:>10,.2f}")
    print("-" * 60)
    print(f"{'Total':<42} ${total:>10,.2f}")

    flagged = [r for r in results if r.issues]
    if flagged or input_problems:
        print("\nChecks:")
        for p in input_problems:
            print(f"  ! {p}")
        for r in flagged:
            print(f"  ! {r.row.name} ({r.row.instance_type}): {'; '.join(r.issues)}")
    else:
        print("\nChecks: all rows priced, no problems found")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Estimate monthly EC2 costs from a CSV.")
    parser.add_argument("input", help="CSV with name, instance_type, count, hours_per_month")
    parser.add_argument("--region", default="ap-southeast-2", help="AWS region code (default: Sydney)")
    parser.add_argument("--out", default="report.csv", help="where to write the report")
    args = parser.parse_args(argv)

    try:
        rows, problems = read_instances(args.input)
    except (OSError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    results = estimate(rows, args.region)
    write_report(results, args.out)
    print_summary(results, problems, args.region)
    print(f"\nReport written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
