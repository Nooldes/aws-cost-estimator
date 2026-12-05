# AWS EC2 Cost Estimator

A small Python tool that estimates the monthly cost of a planned set of EC2 instances. It pulls live on-demand prices from the **AWS Price List API**, checks the input and price data for problems, and writes a cost report.

I built it to learn how AWS pricing data is structured and how to turn it into something a team can use for cost planning.

## What it does

1. **Reads** a CSV of planned instances (name, instance type, count, hours per month)
2. **Validates the input:** skips and reports empty instance types, non-numeric values, zero counts and impossible hours (over 744 a month)
3. **Fetches prices** for each instance type with `boto3` (on-demand, Linux, shared tenancy), looking each type up only once
4. **Checks the prices:** flags unknown instance types (e.g. typos), conflicting prices for the same type, and $0 prices
5. **Writes** `report.csv` and prints a summary sorted by cost, with every issue listed

## Example

Input (`instances.csv`):

```csv
name,instance_type,count,hours_per_month
web servers,t3.medium,3,730
api server,m5.large,2,730
batch jobs,c5.xlarge,1,200
dev box,t3.small,1,160
typo example,t3.mediumm,1,730
bad hours example,t3.micro,1,900
```

Output shape (prices here are illustrative, not live):

```
EC2 monthly cost estimate (ap-southeast-2, on-demand Linux, USD)
------------------------------------------------------------
api server               2 x m5.large     $    175.20
web servers              3 x t3.medium    $    115.63
...
Total                                      $    345.05

Checks:
  ! line 7: hours_per_month must be between 0 and 744, row skipped
  ! typo example (t3.mediumm): no price found (check the instance type and region)
```

## Running it

Requirements: Python 3.8+ and AWS credentials with permission to call `pricing:GetProducts` (the `AWSPriceListServiceFullAccess` managed policy). The Price List API itself is free.

```bash
pip install -r requirements.txt
aws configure                     # or set AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY
python estimator.py instances.csv                          # Sydney by default
python estimator.py instances.csv --region us-east-1 --out us_report.csv
```

## Tests

The tests use a fake Price List client, so they run without AWS access:

```bash
python -m unittest discover -s tests -v
```

They cover input validation, cost maths, duplicate and conflicting prices, unknown instance types, the lookup cache and the report file.

## Notes and limits

- Prices are on-demand only. Savings Plans, Reserved Instances and Spot are not included.
- Covers EC2 compute only, not storage, data transfer or other services.
- When AWS returns more than one price for the same filters, the highest is used and the row is flagged, so estimates err on the side of over, not under.

## Tools

Python · boto3 · AWS Price List API · unittest
