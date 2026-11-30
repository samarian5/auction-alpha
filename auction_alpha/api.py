"""Read-only JSON API over the latest evaluation run."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "docs" / "data" / "opportunities.json"

app = FastAPI(title="Auction Alpha", version="0.1.0")


def _payload() -> dict:
    if not DATA.exists():
        raise HTTPException(503, "no evaluation yet; run `python -m auction_alpha.cli evaluate`")
    return json.loads(DATA.read_text(encoding="utf-8"))


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "data": DATA.exists()}


@app.get("/api/summary")
def summary() -> dict:
    p = _payload()
    return {"meta": p["meta"], "stats": p["stats"]}


@app.get("/api/opportunities")
def opportunities(
    status: str | None = None,
    country: str | None = None,
    min_score: float = 0,
    limit: int = Query(100, le=500),
) -> dict:
    p = _payload()
    rows = p["opportunities"]
    if status:
        rows = [r for r in rows if r["status"] == status]
    if country:
        rows = [r for r in rows if r["country"] == country]
    rows = [r for r in rows if r["score"] >= min_score]
    return {"meta": p["meta"], "count": len(rows), "items": rows[:limit]}


@app.get("/api/opportunities/{opp_id}")
def opportunity(opp_id: str) -> dict:
    for r in _payload()["opportunities"]:
        if r["id"] == opp_id:
            return r
    raise HTTPException(404, "not found")


@app.get("/")
def index() -> FileResponse:
    idx = ROOT / "docs" / "index.html"
    if not idx.exists():
        raise HTTPException(404, "dashboard not built")
    return FileResponse(idx)
