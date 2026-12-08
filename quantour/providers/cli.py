"""Local acquisition CLI. Results are summarized without printing provider data."""

from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys

from quantour.providers import EdgarProvider, NseXbrlProvider, ProviderCache, ProviderError, YahooFinanceProvider


def add_provider_command(subparsers) -> None:
    command = subparsers.add_parser("acquire", help="Stage external financial data in a local, review-only cache")
    providers = command.add_subparsers(dest="provider", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--cache-dir", type=Path, default=Path("data/provider_cache"))
    access = common.add_mutually_exclusive_group()
    access.add_argument("--offline", action="store_true", help="Read only from provider cache")
    access.add_argument("--refresh", action="store_true", help="Acquire a new snapshot")

    edgar = providers.add_parser("edgar", parents=[common], help="SEC Company Facts or recent Submissions")
    edgar.add_argument("dataset", choices=["facts", "submissions"])
    edgar.add_argument("cik")
    edgar.add_argument("--taxonomy")
    edgar.add_argument("--concept")

    yahoo = providers.add_parser("yfinance", parents=[common], help="Local-only Yahoo Finance data")
    yahoo.add_argument("dataset", choices=["prices", "intraday", "quote", "income", "balance", "cashflow"])
    yahoo.add_argument("symbol")
    yahoo.add_argument("--start", type=date.fromisoformat)
    yahoo.add_argument("--end", type=date.fromisoformat, help="Exclusive end date for daily history")
    yahoo.add_argument("--frequency", choices=["yearly", "quarterly"], default="quarterly")
    yahoo.add_argument("--interval", choices=["1m", "5m"], default="5m", help="Bar interval for recent intraday history")

    nse = providers.add_parser("nse", parents=[common], help="Discover XBRL from a permitted filing catalog")
    nse.add_argument("symbol", help="NSE symbol in an exchange export or company ID in a Quantour manifest")
    catalog = nse.add_mutually_exclusive_group(required=True)
    catalog.add_argument("--catalog", type=Path, help="Local exchange export or Quantour source manifest CSV")
    catalog.add_argument("--authorized-catalog-url", help="Authorized HTTPS delivery endpoint for an NSE-format CSV")
    nse.add_argument("--period-end", type=date.fromisoformat)
    nse.add_argument("--scope", choices=["standalone", "consolidated"])
    nse.add_argument("--filing-url", help="Select one catalog revision by URL when more than one matches")
    nse.add_argument("--xbrl", type=Path, help="Local XBRL instance for the selected filing")
    nse.add_argument("--concept", help="Raw XBRL element name to select")


def run_provider_command(args: argparse.Namespace) -> int:
    cache = ProviderCache(args.cache_dir)
    options = {"offline": args.offline, "refresh": args.refresh}
    try:
        if args.provider == "edgar":
            provider = EdgarProvider(cache, user_agent=os.environ.get("QUANTOUR_SEC_USER_AGENT"))
            if args.dataset == "facts":
                result = provider.facts(args.cik, taxonomy=args.taxonomy, concept=args.concept, **options)
            else:
                if args.taxonomy or args.concept:
                    raise ValueError("--taxonomy and --concept apply only to SEC facts.")
                result = provider.submissions(args.cik, **options)
            artifacts, records = result.artifacts, result.records
        elif args.provider == "yfinance":
            result = YahooFinanceProvider(cache).acquire(
                args.symbol, args.dataset, start=args.start, end=args.end, frequency=args.frequency,
                interval=args.interval, **options,
            )
            artifacts, records = result.artifacts, result.records
        else:
            nse = NseXbrlProvider(cache)
            result = nse.discover(args.catalog or args.authorized_catalog_url, args.symbol,
                                  start=args.period_end, end=args.period_end, **options)
            artifacts = result.artifacts
            records = [
                row for row in result.records
                if (not args.scope or row["scope"] == args.scope)
                and (not args.filing_url or row["filing_url"] == args.filing_url)
            ]
            if args.xbrl:
                if len(records) != 1:
                    raise ValueError("Select exactly one filing with --period-end, --scope, or --filing-url.")
                result = nse.facts(records[0], args.xbrl, concept=args.concept, **options)
                artifacts, records = artifacts + result.artifacts, result.records
            elif args.concept:
                raise ValueError("--concept requires --xbrl.")
    except (ProviderError, ValueError, OSError) as exc:
        print(f"Acquisition failed: {exc}", file=sys.stderr)
        return 1

    print(json.dumps({
        "provider": result.provider,
        "dataset": result.dataset,
        "entity": result.entity,
        "record_count": len(records),
        "restricted": result.restricted,
        "review_status": result.review_status,
        "artifacts": [
            {"source_url": a.source_url, "sha256": a.sha256, "retrieved_at": a.retrieved_at,
             "cache_status": a.cache_status, "path": str(a.path), "warning": a.warning}
            for a in artifacts
        ],
    }, indent=2))
    return 0
