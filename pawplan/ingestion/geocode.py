"""Geocode addresses via ALS / Nominatim with district-centroid fallback + cache."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from pawplan.database.db import get_connection, init_database
from pawplan.normalize import normalize_district

ROOT = Path(__file__).resolve().parents[2]
CACHE_PATH = ROOT / "data" / "staging" / "geocode_cache.json"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
ALS_LOOKUP = "https://www.als.gov.hk/lookup"
USER_AGENT = "PawPlanHK/0.3 (COM4101 academic; educational use)"
HK_BBOX = (22.10, 22.58, 113.82, 114.45)

# Approximate administrative centroids for midterm map readiness.
# Used only when Nominatim cannot resolve a place/address.
DISTRICT_CENTROIDS: dict[str, tuple[float, float]] = {
    "Central/Western": (22.2819, 114.1557),
    "Wan Chai": (22.2760, 114.1750),
    "Eastern": (22.2840, 114.2240),
    "Southern": (22.2470, 114.1600),
    "Yau Tsim Mong": (22.3110, 114.1700),
    "Mong Kok": (22.3193, 114.1694),
    "Sham Shui Po": (22.3307, 114.1622),
    "Kowloon City": (22.3300, 114.1910),
    "Wong Tai Sin": (22.3420, 114.1930),
    "Kwun Tong": (22.3120, 114.2250),
    "Kwai Tsing": (22.3550, 114.1270),
    "Tsuen Wan": (22.3710, 114.1140),
    "Tuen Mun": (22.3910, 113.9770),
    "Yuen Long": (22.4445, 114.0220),
    "North": (22.4940, 114.1380),
    "Tai Po": (22.4500, 114.1650),
    "Sha Tin": (22.3870, 114.1950),
    "Sai Kung": (22.3820, 114.2730),
    "Islands": (22.2860, 113.9430),
}


def is_district_centroid(district: str | None, lat: Any, lon: Any) -> bool:
    if lat is None or lon is None or not district:
        return False
    key = normalize_district(district)
    if not key or key not in DISTRICT_CENTROIDS:
        return False
    clat, clon = DISTRICT_CENTROIDS[key]
    try:
        return abs(float(lat) - clat) < 1e-6 and abs(float(lon) - clon) < 1e-6
    except (TypeError, ValueError):
        return False


def stable_jitter(place_id: str, lat: float, lon: float) -> tuple[float, float]:
    """Spread stacked district-centroid pins so they remain clickable."""
    digest = hashlib.md5((place_id or "").encode("utf-8")).hexdigest()
    seed = int(digest[:8], 16) % 360
    dlat = 0.0035 * ((seed % 17) / 16.0 - 0.5)
    dlon = 0.0038 * (((seed // 17) % 17) / 16.0 - 0.5)
    return lat + dlat, lon + dlon


def _load_cache() -> dict:
    if CACHE_PATH.exists():
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    return {}


def _save_cache(cache: dict) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _in_hong_kong(lat: float, lon: float) -> bool:
    south, north, west, east = HK_BBOX
    return south <= lat <= north and west <= lon <= east


def _als_geo(payload: dict) -> tuple[float, float] | None:
    suggested = payload.get("SuggestedAddress") or []
    if not suggested:
        return None
    first = suggested[0] if isinstance(suggested, list) else suggested
    address = ((first or {}).get("Address") or {}).get("PremisesAddress") or {}
    geo = address.get("GeospatialInformation")
    if isinstance(geo, list):
        geo = geo[0] if geo else None
    if not isinstance(geo, dict):
        return None
    try:
        lat = float(geo.get("Latitude"))
        lon = float(geo.get("Longitude"))
    except (TypeError, ValueError):
        return None
    if not _in_hong_kong(lat, lon):
        return None
    score = ((first or {}).get("ValidationInformation") or {}).get("Score")
    try:
        if score is not None and float(score) < 40:
            return None
    except (TypeError, ValueError):
        pass
    return lat, lon


def _als(query: str, sleep_s: float) -> dict | None:
    params = urllib.parse.urlencode({"q": query, "n": 1})
    req = urllib.request.Request(
        f"{ALS_LOOKUP}?{params}",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        time.sleep(sleep_s)
        return None
    time.sleep(sleep_s)
    coords = _als_geo(data if isinstance(data, dict) else {})
    if not coords:
        return None
    lat, lon = coords
    return {
        "lat": lat,
        "lon": lon,
        "display_name": query,
        "provider": "als",
        "precision": "address_or_place",
    }


def _nominatim(query: str, sleep_s: float) -> dict | None:
    params = urllib.parse.urlencode(
        {
            "q": query,
            "format": "json",
            "limit": 1,
            "viewbox": "113.8,22.6,114.5,22.1",
            "bounded": 0,
        }
    )
    req = urllib.request.Request(
        f"{NOMINATIM}?{params}",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        time.sleep(sleep_s)
        return None
    time.sleep(sleep_s)
    if not data:
        return None
    item = data[0]
    return {
        "lat": float(item["lat"]),
        "lon": float(item["lon"]),
        "display_name": item.get("display_name"),
        "provider": "nominatim",
        "precision": "address_or_place",
    }


def geocode_place(
    *,
    name: str | None,
    address: str | None,
    district: str | None,
    cache: dict,
    sleep_s: float = 1.1,
    allow_centroid: bool = True,
    use_network: bool = True,
) -> dict | None:
    district_norm = normalize_district(district) if district else None
    als_queries = []
    if address:
        als_queries.append(address)
    if name and district_norm:
        als_queries.append(f"{name} {district_norm}")
    if name:
        als_queries.append(name)

    nominatim_queries = []
    if address:
        nominatim_queries.append(f"{address}, Hong Kong")
    if name and district_norm:
        nominatim_queries.append(f"{name}, {district_norm}, Hong Kong")
    if name:
        nominatim_queries.append(f"{name}, Hong Kong")
    if district_norm:
        nominatim_queries.append(f"{district_norm}, Hong Kong")

    for q in als_queries:
        key = f"als::{q}"
        if key in cache:
            cached = cache[key]
            if cached and not is_district_centroid(district, cached.get("lat"), cached.get("lon")):
                return cached
            continue
        if not use_network:
            continue
        result = _als(q, sleep_s=min(sleep_s, 0.2) if sleep_s else 0.15)
        cache[key] = result
        _save_cache(cache)
        if result:
            return result

    for q in nominatim_queries:
        key = f"nominatim::{q}"
        if key in cache:
            cached = cache[key]
            if cached and not is_district_centroid(district, cached.get("lat"), cached.get("lon")):
                return cached
            continue
        if not use_network:
            continue
        result = _nominatim(q, sleep_s=sleep_s)
        cache[key] = result
        _save_cache(cache)
        if result:
            return result

    if allow_centroid and district_norm in DISTRICT_CENTROIDS:
        lat, lon = DISTRICT_CENTROIDS[district_norm]
        result = {
            "lat": lat,
            "lon": lon,
            "display_name": f"{district_norm} district centroid",
            "provider": "district_centroid",
            "precision": "district",
        }
        cache[f"centroid::{district_norm}"] = result
        _save_cache(cache)
        return result
    return None


def coverage_report() -> dict:
    conn = get_connection()
    try:
        r_total = conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0]
        r_geo = conn.execute(
            "SELECT COUNT(*) FROM restaurants WHERE latitude IS NOT NULL AND longitude IS NOT NULL"
        ).fetchone()[0]
        p_total = conn.execute("SELECT COUNT(*) FROM parks").fetchone()[0]
        p_geo = conn.execute(
            "SELECT COUNT(*) FROM parks WHERE latitude IS NOT NULL AND longitude IS NOT NULL"
        ).fetchone()[0]
        try:
            pl_total = conn.execute("SELECT COUNT(*) FROM places").fetchone()[0]
            pl_geo = conn.execute(
                "SELECT COUNT(*) FROM places WHERE latitude IS NOT NULL AND longitude IS NOT NULL"
            ).fetchone()[0]
        except Exception:
            pl_total = pl_geo = 0
        return {
            "restaurants_total": r_total,
            "restaurants_geocoded": r_geo,
            "restaurants_coverage": round(r_geo / r_total, 3) if r_total else 0,
            "parks_total": p_total,
            "parks_geocoded": p_geo,
            "parks_coverage": round(p_geo / p_total, 3) if p_total else 0,
            "places_total": pl_total,
            "places_geocoded": pl_geo,
            "places_coverage": round(pl_geo / pl_total, 3) if pl_total else 0,
        }
    finally:
        conn.close()


def _fill_table_coords(
    conn,
    *,
    table: str,
    id_col: str,
    cache: dict,
    stats: dict,
    prefix: str,
) -> None:
    rows = conn.execute(
        f"""
        SELECT {id_col} AS entity_id, name_en, name_zh, address, district
        FROM {table}
        WHERE latitude IS NULL OR longitude IS NULL
        ORDER BY {id_col}
        """
    ).fetchall()
    for idx, row in enumerate(rows, 1):
        stats[f"{prefix}_attempted"] = stats.get(f"{prefix}_attempted", 0) + 1
        result = geocode_place(
            name=row["name_en"] or row["name_zh"],
            address=row["address"],
            district=row["district"],
            cache=cache,
            sleep_s=0,
            allow_centroid=True,
            use_network=False,
        )
        if result:
            conn.execute(
                f"UPDATE {table} SET latitude = ?, longitude = ? WHERE {id_col} = ?",
                (result["lat"], result["lon"], row["entity_id"]),
            )
            stats[f"{prefix}_filled"] = stats.get(f"{prefix}_filled", 0) + 1
            provider = result.get("provider") or "unknown"
            stats["by_provider"][provider] = stats["by_provider"].get(provider, 0) + 1
        if idx % 50 == 0:
            conn.commit()
    conn.commit()


def ensure_coordinates() -> dict:
    """Fill missing coordinates from cache or district centroids. No network."""
    cache = _load_cache()
    conn = get_connection()
    stats = {
        "restaurants_attempted": 0,
        "restaurants_filled": 0,
        "parks_attempted": 0,
        "parks_filled": 0,
        "places_attempted": 0,
        "places_filled": 0,
        "by_provider": {},
    }
    try:
        _fill_table_coords(
            conn, table="restaurants", id_col="restaurant_id", cache=cache, stats=stats, prefix="restaurants"
        )
        _fill_table_coords(
            conn, table="parks", id_col="park_id", cache=cache, stats=stats, prefix="parks"
        )
        try:
            _fill_table_coords(
                conn, table="places", id_col="place_id", cache=cache, stats=stats, prefix="places"
            )
        except Exception:
            pass
    finally:
        conn.close()
    return {"run": stats, "coverage": coverage_report()}


def _rows_to_geocode(conn, table: str, id_col: str, replace_centroids: bool) -> list:
    rows = conn.execute(
        f"""
        SELECT {id_col} AS entity_id, name_en, name_zh, address, district, latitude, longitude
        FROM {table}
        ORDER BY {id_col}
        """
    ).fetchall()
    selected = []
    for row in rows:
        missing = row["latitude"] is None or row["longitude"] is None
        centroid = is_district_centroid(row["district"], row["latitude"], row["longitude"])
        if missing or (replace_centroids and centroid):
            selected.append(row)
    return selected


def _geocode_table(
    conn,
    *,
    table: str,
    id_col: str,
    cache: dict,
    stats: dict,
    prefix: str,
    limit: int | None,
    sleep_s: float,
    centroid_only: bool,
    replace_centroids: bool,
) -> None:
    rows = _rows_to_geocode(conn, table, id_col, replace_centroids=replace_centroids)
    if limit is not None:
        rows = rows[:limit]
    allow_centroid = centroid_only or not replace_centroids
    for idx, row in enumerate(rows, 1):
        stats[f"{prefix}_attempted"] = stats.get(f"{prefix}_attempted", 0) + 1
        was_centroid = is_district_centroid(row["district"], row["latitude"], row["longitude"])
        result = geocode_place(
            name=row["name_en"] or row["name_zh"],
            address=row["address"],
            district=row["district"],
            cache=cache,
            sleep_s=sleep_s,
            allow_centroid=allow_centroid and not was_centroid,
            use_network=not centroid_only,
        )
        if result and result.get("provider") != "district_centroid":
            conn.execute(
                f"UPDATE {table} SET latitude = ?, longitude = ? WHERE {id_col} = ?",
                (result["lat"], result["lon"], row["entity_id"]),
            )
            stats[f"{prefix}_filled"] = stats.get(f"{prefix}_filled", 0) + 1
            provider = result.get("provider") or "unknown"
            stats["by_provider"][provider] = stats["by_provider"].get(provider, 0) + 1
        elif result and not was_centroid:
            conn.execute(
                f"UPDATE {table} SET latitude = ?, longitude = ? WHERE {id_col} = ?",
                (result["lat"], result["lon"], row["entity_id"]),
            )
            stats[f"{prefix}_filled"] = stats.get(f"{prefix}_filled", 0) + 1
            provider = result.get("provider") or "unknown"
            stats["by_provider"][provider] = stats["by_provider"].get(provider, 0) + 1
        conn.commit()
        if idx % 10 == 0 or idx == len(rows):
            print(
                f"{prefix}: {idx}/{len(rows)} filled={stats.get(f'{prefix}_filled', 0)}",
                flush=True,
            )


def geocode_missing(
    target: str = "all",
    limit: int | None = None,
    sleep_s: float = 1.1,
    centroid_only: bool = False,
    replace_centroids: bool = True,
) -> dict:
    init_database()
    cache = _load_cache()
    conn = get_connection()
    stats = {
        "restaurants_attempted": 0,
        "restaurants_filled": 0,
        "parks_attempted": 0,
        "parks_filled": 0,
        "places_attempted": 0,
        "places_filled": 0,
        "by_provider": {},
    }

    try:
        if target in {"restaurants", "all"}:
            _geocode_table(
                conn,
                table="restaurants",
                id_col="restaurant_id",
                cache=cache,
                stats=stats,
                prefix="restaurants",
                limit=limit,
                sleep_s=sleep_s,
                centroid_only=centroid_only,
                replace_centroids=replace_centroids and not centroid_only,
            )
        if target in {"parks", "all"}:
            _geocode_table(
                conn,
                table="parks",
                id_col="park_id",
                cache=cache,
                stats=stats,
                prefix="parks",
                limit=limit if target == "parks" else None,
                sleep_s=sleep_s,
                centroid_only=centroid_only,
                replace_centroids=replace_centroids and not centroid_only,
            )
        if target in {"places", "all"}:
            try:
                _geocode_table(
                    conn,
                    table="places",
                    id_col="place_id",
                    cache=cache,
                    stats=stats,
                    prefix="places",
                    limit=limit if target == "places" else None,
                    sleep_s=sleep_s,
                    centroid_only=centroid_only,
                    replace_centroids=replace_centroids and not centroid_only,
                )
            except Exception as exc:
                stats["places_error"] = str(exc)
    finally:
        conn.close()

    report = {"run": stats, "coverage": coverage_report()}
    report_path = ROOT / "data" / "staging" / "geocode_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Geocode missing restaurant/park coords")
    parser.add_argument("--target", choices=["restaurants", "parks", "places", "all"], default="all")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--sleep", type=float, default=1.1)
    parser.add_argument(
        "--centroid-only",
        action="store_true",
        help="Skip Nominatim; fill missing coords with district centroids",
    )
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument(
        "--clear-negative-cache",
        action="store_true",
        help="Remove failed Nominatim cache entries before running",
    )
    parser.add_argument(
        "--keep-centroids",
        action="store_true",
        help="Only fill NULL coords; do not overwrite district centroids",
    )
    args = parser.parse_args()

    if args.clear_negative_cache and CACHE_PATH.exists():
        cache = _load_cache()
        cleaned = {k: v for k, v in cache.items() if v}
        _save_cache(cleaned)
        print(f"cleared negative cache entries; kept {len(cleaned)}")

    if args.report_only:
        print(json.dumps(coverage_report(), ensure_ascii=False, indent=2))
        return

    result = geocode_missing(
        args.target,
        args.limit,
        args.sleep,
        centroid_only=args.centroid_only,
        replace_centroids=not args.keep_centroids,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
