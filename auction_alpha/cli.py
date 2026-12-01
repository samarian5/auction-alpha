"""Command line interface.

    python -m auction_alpha.cli run --ebay          # scan, fetch evidence, evaluate
    python -m auction_alpha.cli scan --details 40
    python -m auction_alpha.cli evaluate
    python -m auction_alpha.cli serve --port 8000
    python -m auction_alpha.cli demo                # synthetic fixtures, never live data
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from rich.console import Console
from rich.table import Table

from .config import load_config
from .runner import evaluate, load_latest_lots, refresh_ebay, refresh_retail, scan
from .util import iso, utcnow

console = Console()
log = logging.getLogger("auction_alpha")


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def cmd_scan(args: argparse.Namespace) -> int:
    cfg = load_config()
    res = scan(
        cfg,
        sources=args.sources.split(",") if args.sources else None,
        max_pages=args.pages,
        max_details=args.details,
        days_ahead=args.days,
        with_details=not args.no_details,
        full=getattr(args, "all", False),
        max_auctions=getattr(args, "max_auctions", 200),
        pages_per_auction=getattr(args, "auction_pages", 1),
        include_categories=not getattr(args, "no_categories", False),
        all_regions=getattr(args, "all_regions", False),
        max_bid_eur=getattr(args, "max_bid", None),
        max_lots=getattr(args, "max_lots", 20000),
        budget_min=getattr(args, "budget_min", None),
    )
    console.print_json(json.dumps({k: v for k, v in res["stats"].items() if k != "lots"}))
    if res["lots"]:
        t = Table(title="Newest lots")
        for col in ("lot", "country", "closes", "bid", "title"):
            t.add_column(col)
        for lot in sorted(res["lots"], key=lambda l: l.closing_at or "")[:10]:
            t.add_row(lot.lot_id, lot.country, (lot.closing_at or "")[:16], f"€{(lot.current_bid_cents or 0)/100:,.0f}", lot.title[:48])
        console.print(t)
    return 0


def cmd_ebay(args: argparse.Namespace) -> int:
    cfg = load_config()
    queries: list[str] = []
    if args.queries:
        queries = [q.strip() for q in args.queries.split("|") if q.strip()]
    if args.auto or not queries:
        lots = load_latest_lots(cfg.root)
        for lot in lots[: args.limit]:
            if lot.title:
                queries.append(lot.title[:70])
    queries = list(dict.fromkeys(queries))[: args.limit]
    obs = refresh_ebay(cfg, queries, pages=1, limit_per_query=args.per_query)
    console.print(f"[green]{len(obs)} observations[/] from {len(queries)} queries")
    if obs:
        from .runner import _append_jsonl, observation_path

        added = _append_jsonl(observation_path(cfg.root, utcnow()), [o.to_dict() for o in obs], ("id",))
        console.print(f"[green]{added} new observation rows[/] persisted")
    return 0


def cmd_retail(args: argparse.Namespace) -> int:
    """Fetch replacement-price anchors for explicit product queries."""
    cfg = load_config()
    from .identify import extract_family, extract_mpns, find_brand
    from .runner import _append_jsonl, observation_path

    queries: list[tuple[str, str, str | None, str]] = []
    for raw in args.queries.split("|"):
        q = raw.strip()
        if not q:
            continue
        brand = find_brand(q)[0]
        mpns = extract_mpns(q, brand) if brand else []
        queries.append((q, brand, mpns[0] if mpns else None, extract_family(q, brand) if brand else ""))
    obs = refresh_retail(cfg, queries, limit_per_query=args.per_query)
    _append_jsonl(observation_path(cfg.root, utcnow()), [o.to_dict() for o in obs], ("id",))
    console.print(f"[green]{len(obs)} retail anchors[/] from {len(queries)} queries")
    for o in obs[:10]:
        console.print(f"  €{o.price_cents/100:>8,.2f}  {o.title[:70]}  {o.url}")
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    cfg = load_config()
    payload = evaluate(cfg, write=not args.dry_run)
    s = payload["stats"]
    console.print(
        f"[bold]{s['lots']}[/] lots · [green]{s['actionable']} actionable[/] · "
        f"{s['review']} review · {s['watching']} watching · {s['valued']} valued · {s['rejected']} rejected"
    )
    t = Table(title="Top opportunities")
    for col in ("score", "status", "bid", "max", "profit", "roi", "conf", "title"):
        t.add_column(col)
    for r in payload["opportunities"][: args.top]:
        t.add_row(
            f"{r['score']:.0f}", r["status"], f"€{r['current_bid']:,.0f}", f"€{r['max_bid']:,.0f}",
            f"€{r['profit']:,.0f}", f"{r['roi']:.0%}", f"{r['confidence']:.0%}", r["title"][:50],
        )
    console.print(t)
    if not args.dry_run:
        from .report import digest_markdown

        (cfg.root / "docs" / "digest.md").write_text(digest_markdown(payload), encoding="utf-8")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config()
    scan(cfg, max_pages=args.pages, max_details=args.details, with_details=not args.no_details,
         days_ahead=getattr(args, "days", 21),
         full=getattr(args, "all", False), max_auctions=getattr(args, "max_auctions", 200),
         pages_per_auction=getattr(args, "auction_pages", 1),
         include_categories=not getattr(args, "no_categories", False),
         all_regions=getattr(args, "all_regions", False),
         max_bid_eur=getattr(args, "max_bid", None),
         max_lots=getattr(args, "max_lots", 400),
         budget_min=getattr(args, "budget_min", None))
    lots = load_latest_lots(cfg.root)
    if args.ebay:
        queries = []
        from .identify import identify, search_query

        for lot in lots[: args.ebay_queries]:
            item = identify(lot)
            q = search_query(item, lot.title[:60])
            if q and q not in queries:
                queries.append(q)
        obs = refresh_ebay(cfg, queries, limit_per_query=12)
        from .runner import _append_jsonl, observation_path

        _append_jsonl(observation_path(cfg.root, utcnow()), [o.to_dict() for o in obs], ("id",))
        console.print(f"[green]{len(obs)} market observations[/] across {len(queries)} queries")
    if args.retail:
        from .runner import _append_jsonl, observation_path, retail_queries

        queries = retail_queries(lots, args.retail_queries)
        obs = refresh_retail(cfg, queries)
        _append_jsonl(observation_path(cfg.root, utcnow()), [o.to_dict() for o in obs], ("id",))
        console.print(f"[green]{len(obs)} retail anchors[/] across {len(queries)} product queries")
    return cmd_evaluate(argparse.Namespace(dry_run=False, top=args.top))


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("auction_alpha.api:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    from .store import Store

    cfg = load_config()
    db = cfg.root / "data/auction_alpha.sqlite"
    if not db.exists():
        console.print("no database yet — run `evaluate` first")
        return 1
    console.print_json(json.dumps(Store(db).stats()))
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """Synthetic end-to-end run used by tests and first-time setup."""
    from .demo import run_demo

    cfg = load_config()
    payload = run_demo(cfg)
    console.print(f"[green]demo payload[/]: {payload['stats']['lots']} lots, {payload['stats']['actionable']} actionable")
    console.print(f"wrote {cfg.root / 'docs/data/opportunities.json'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="auction-alpha", description="Auction arbitrage engine")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("scan", help="discover and persist auction lots")
    s.add_argument("--sources", help="comma-separated: troostwijk,surplex,vavato")
    s.add_argument("--pages", type=int, default=2)
    s.add_argument("--details", type=int, default=80, help="max detail pages per run")
    s.add_argument("--days", type=int, default=21, help="only lots closing within N days")
    s.add_argument("--no-details", action="store_true")
    s.add_argument("--all", action="store_true", help="discover the full auction catalog, not just target categories")
    s.add_argument("--all-regions", action="store_true", help="keep lots outside the target collection region")
    s.add_argument("--max-auctions", type=int, default=200, help="max auctions to walk in --all mode")
    s.add_argument("--auction-pages", type=int, default=1, help="lot pages per auction in --all mode")
    s.add_argument("--max-lots", type=int, default=20000, help="max lots kept per source")
    s.add_argument("--budget-min", type=float, help="wall-clock budget for --all discovery, in minutes")
    s.add_argument("--max-bid", type=int, help="drop lots whose current bid exceeds this EUR amount")
    s.add_argument("--no-categories", action="store_true", help="skip category pages in --all mode")
    s.set_defaults(func=cmd_scan)

    e = sub.add_parser("ebay", help="refresh eBay active-listing evidence")
    e.add_argument("--queries", help="pipe-separated queries")
    e.add_argument("--auto", action="store_true")
    e.add_argument("--limit", type=int, default=25)
    e.add_argument("--per-query", type=int, default=30)
    e.set_defaults(func=cmd_ebay)

    rt = sub.add_parser("retail", help="fetch distributor replacement prices")
    rt.add_argument("--queries", required=True, help="pipe-separated product queries")
    rt.add_argument("--per-query", type=int, default=4)
    rt.set_defaults(func=cmd_retail)

    v = sub.add_parser("evaluate", help="value lots and rebuild the dashboard")
    v.add_argument("--dry-run", action="store_true")
    v.add_argument("--top", type=int, default=15)
    v.set_defaults(func=cmd_evaluate)

    r = sub.add_parser("run", help="scan + optional eBay + evaluate")
    r.add_argument("--pages", type=int, default=2)
    r.add_argument("--details", type=int, default=60)
    r.add_argument("--ebay", action="store_true")
    r.add_argument("--ebay-queries", type=int, default=12)
    r.add_argument("--retail", action="store_true", help="fetch distributor replacement prices")
    r.add_argument("--retail-queries", type=int, default=15)
    r.add_argument("--all", action="store_true", help="discover the full auction catalog")
    r.add_argument("--all-regions", action="store_true", help="keep lots outside the target collection region")
    r.add_argument("--max-auctions", type=int, default=200)
    r.add_argument("--auction-pages", type=int, default=1)
    r.add_argument("--max-bid", type=int, help="drop lots whose current bid exceeds this EUR amount")
    r.add_argument("--no-categories", action="store_true")
    r.add_argument("--max-lots", type=int, default=400, help="max lots kept per source in --all mode")
    r.add_argument("--budget-min", type=float, help="wall-clock budget for --all discovery, in minutes")
    r.add_argument("--days", type=int, default=21, help="closing window in days; 0 = no limit")
    r.add_argument("--no-details", action="store_true")
    r.add_argument("--top", type=int, default=15)
    r.set_defaults(func=cmd_run)

    sv = sub.add_parser("serve", help="run the read-only API + dashboard")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--reload", action="store_true")
    sv.set_defaults(func=cmd_serve)

    st = sub.add_parser("stats", help="database counters")
    st.set_defaults(func=cmd_stats)

    d = sub.add_parser("demo", help="synthetic end-to-end run")
    d.set_defaults(func=cmd_demo)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
