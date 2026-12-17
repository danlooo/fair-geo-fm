#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["pandas"]
# ///
"""Build the flux towers of the flux tower tutorial from ICOS.

Writes ``guide/tutorials/fluxtowers/towers.geojson``: one point per tower with
its ICOS station id (``site``) and name, ecosystem type (IGBP), a year and the tower's
measured annual net ecosystem exchange (NEE) of that year.

The towers are the ICOS ecosystem stations with an ``ETC L2 Fluxnet
(half-hourly)`` product (CC BY 4.0), found in the ICOS metadata
(SPARQL) and downloaded from the ICOS Carbon Portal, which asks only to accept
the licence, no login. Annual NEE is the sum of the half-hourly gap-filled
``NEE_VUT_REF`` (µmol CO2 m⁻² s⁻¹), in g C m⁻² yr⁻¹. A year counts if it has
every half hour and at least ``--min-measured`` of them measured rather than
gap-filled (``NEE_VUT_REF_QC`` 0), and lies within the embeddings' years. Each
tower takes its latest such year.

Only towers in ``--bbox`` count, by default mainland Europe and the British
Isles, which leaves out ICOS towers in Greenland and French Guiana.

``--towers`` towers are picked greedily for diversity: each next tower comes
from the ecosystem type with the fewest picked so far and, among those, lies
farthest from the towers picked already.
"""

import argparse
import http.client
import csv
import io
import json
import math
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "guide" / "tutorials" / "fluxtowers" / "towers.geojson"
SPARQL = "https://meta.icos-cp.eu/sparql"
LICENCE_ACCEPT = "https://data.icos-cp.eu/licence_accept?ids="
QUERY = """
prefix cpmeta: <http://meta.icos-cp.eu/ontologies/cpmeta/>
prefix prov: <http://www.w3.org/ns/prov#>
select ?dobj ?end ?id ?name ?lat ?lon ?ecosystem where {
  ?dobj cpmeta:hasObjectSpec <http://meta.icos-cp.eu/resources/cpmeta/etcL2Fluxnet> .
  FILTER NOT EXISTS {[] cpmeta:isNextVersionOf ?dobj}
  ?dobj cpmeta:wasAcquiredBy ?acquisition .
  ?acquisition prov:wasAssociatedWith ?station ; prov:endedAtTime ?end .
  ?station cpmeta:hasStationId ?id ; cpmeta:hasName ?name ;
           cpmeta:hasLatitude ?lat ; cpmeta:hasLongitude ?lon ;
           cpmeta:hasEcosystemType/rdfs:label ?ecosystem .
}
"""
EUROPE = "-11,35,40,71.5"  # west,south,east,north
ATTEMPTS = 3
HALF_HOUR_S = 1800
GRAMS_C_PER_MICROMOL_CO2 = 12.011e-6


def stations() -> list[list[dict]]:
    """The current ETC L2 Fluxnet objects of every ICOS ecosystem station,
    newest first: a few stations have more than one."""
    request = urllib.request.Request(
        SPARQL,
        data=urllib.parse.urlencode({"query": QUERY}).encode(),
        headers={"Accept": "text/csv"},
    )
    with urllib.request.urlopen(request, timeout=300) as response:
        rows = list(csv.DictReader(io.TextIOWrapper(response, encoding="utf-8")))
    by_station: dict[str, list[dict]] = {}
    for row in sorted(rows, key=lambda row: row["end"], reverse=True):
        by_station.setdefault(row["id"], []).append(row)
    return [by_station[id] for id in sorted(by_station)]


def download(dobj: str, cache_dir: Path | None) -> Path:
    """The object's zip, downloaded after accepting its licence."""
    name = dobj.rsplit("/", 1)[1]
    if cache_dir is not None and (cache_dir / f"{name}.zip").exists():
        return cache_dir / f"{name}.zip"
    target = (cache_dir or Path(tempfile.mkdtemp())) / f"{name}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    ids = urllib.parse.quote(json.dumps([name]))
    for attempt in range(ATTEMPTS):
        try:
            with opener.open(LICENCE_ACCEPT + ids, timeout=600) as response:
                content = response.read()
            break
        except (http.client.IncompleteRead, ConnectionError, TimeoutError):
            if attempt == ATTEMPTS - 1:
                raise
    partial = target.with_suffix(".part")
    partial.write_bytes(content)
    partial.rename(target)
    return target


def annual_nee(archive: Path) -> pd.DataFrame:
    """Annual NEE, half-hour count and measured fraction per calendar year."""
    with zipfile.ZipFile(archive) as zipped:
        member = next(name for name in zipped.namelist() if name.endswith(".csv"))
        with zipped.open(member) as file:
            data = pd.read_csv(
                file,
                usecols=["TIMESTAMP_START", "NEE_VUT_REF", "NEE_VUT_REF_QC"],
                na_values=[-9999],
            )
    data["year"] = data["TIMESTAMP_START"] // 100_000_000
    data = data.dropna(subset=["NEE_VUT_REF"])
    return data.groupby("year").agg(
        nee=("NEE_VUT_REF", lambda nee: nee.sum() * HALF_HOUR_S * GRAMS_C_PER_MICROMOL_CO2),
        half_hours=("NEE_VUT_REF", "size"),
        measured=("NEE_VUT_REF_QC", lambda qc: (qc == 0).mean()),
    )


def best_year(objects: list[dict], args: argparse.Namespace) -> dict | None:
    """The station with its latest complete, well-measured year, or None."""
    for station in objects:
        try:
            archive = download(station["dobj"], args.cache_dir)
            break
        except urllib.error.HTTPError as error:
            print(f"{station['id']}: {station['dobj']} not downloadable ({error.code})")
    else:
        return None
    try:
        years = annual_nee(archive)
    except ValueError:  # usecols: a few files have no NEE
        print(f"{station['id']}: no NEE_VUT_REF")
        return None
    finally:
        if args.cache_dir is None:
            archive.unlink()
    complete = years["half_hours"] >= 365 * 48
    good = years[complete & (years["measured"] >= args.min_measured)]
    good = good[(good.index >= args.first_year) & (good.index <= args.last_year)]
    if good.empty:
        print(f"{station['id']}: no usable year")
        return None
    year = int(good.index.max())
    print(f"{station['id']}: {year}, {good.loc[year, 'nee']:.0f} g C/m²/yr")
    return {**station, "year": year, **good.loc[year].to_dict()}


def distance_km(a: dict, b: dict) -> float:
    """Great-circle distance between two towers."""
    lat_a, lon_a, lat_b, lon_b = map(
        math.radians, (float(a["lat"]), float(a["lon"]), float(b["lat"]), float(b["lon"]))
    )
    cosine = math.sin(lat_a) * math.sin(lat_b) + math.cos(lat_a) * math.cos(lat_b) * math.cos(
        lon_a - lon_b
    )
    return 6371 * math.acos(max(-1.0, min(1.0, cosine)))


def pick(towers: list[dict], count: int) -> list[dict]:
    """Towers spread over ecosystem types first, then over space."""
    picked: list[dict] = []
    left = list(towers)
    while left and len(picked) < count:
        per_type = {tower["ecosystem"]: 0 for tower in left}
        for tower in picked:
            per_type[tower["ecosystem"]] = per_type.get(tower["ecosystem"], 0) + 1

        def score(tower: dict) -> tuple:
            nearest = min((distance_km(tower, other) for other in picked), default=0.0)
            return (-per_type[tower["ecosystem"]], nearest, tower["id"])

        best = max(left, key=score)
        picked.append(best)
        left.remove(best)
    return sorted(picked, key=lambda tower: tower["id"])


def feature(tower: dict) -> dict:
    return {
        "type": "Feature",
        "geometry": {
            "type": "Point",
            "coordinates": [round(float(tower["lon"]), 5), round(float(tower["lat"]), 5)],
        },
        "properties": {
            "site": tower["id"],
            "name": tower["name"],
            "ecosystem": tower["ecosystem"],
            "year": tower["year"],
            "nee": round(tower["nee"], 1),
            "measured": round(tower["measured"], 2),
            "source": tower["dobj"],
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--towers", type=int, default=20, help="towers to pick (default: 20)")
    parser.add_argument("--first-year", type=int, default=2017)
    parser.add_argument("--last-year", type=int, default=2025)
    parser.add_argument(
        "--min-measured",
        type=float,
        default=0.3,
        help="least fraction of measured, not gap-filled, half hours (default: 0.3)",
    )
    parser.add_argument(
        "--cache-dir", type=Path, help="keep the downloaded zips here (default: discard)"
    )
    parser.add_argument(
        "--bbox",
        default=EUROPE,
        help=f"west,south,east,north of the towers to use (default: {EUROPE}, Europe)",
    )
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()

    west, south, east, north = map(float, args.bbox.split(","))
    inside = [
        objects
        for objects in stations()
        if west <= float(objects[0]["lon"]) <= east and south <= float(objects[0]["lat"]) <= north
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        towers = [t for t in pool.map(lambda s: best_year(s, args), inside) if t]
    picked = pick(towers, args.towers)
    collection = {
        "type": "FeatureCollection",
        "attribution": "ICOS ETC L2 Fluxnet (half-hourly), ICOS ERIC, CC BY 4.0",
        "features": [feature(tower) for tower in picked],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(collection, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(picked)} of {len(towers)} usable towers written to {args.output}")


if __name__ == "__main__":
    main()
