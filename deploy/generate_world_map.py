#!/usr/bin/env python3
"""Render frontend/src/lib/worldMap.ts from Natural Earth country shapes.

Why generate rather than depend on a mapping library: the dashboard needs
exactly one thing from one - a filled outline per country - and the
cheapest way to get it is to do the projection once, here, and ship the
resulting SVG path strings. That keeps d3-geo, topojson-client and a
runtime TopoJSON decode out of the browser bundle entirely; the generated
file is plain data with no code around it.

Inputs are fetched over the network (both are public-domain / open data):
  * world-atlas countries-110m.json - TopoJSON of Natural Earth's 110m
    admin-0 countries, which carry ISO 3166-1 *numeric* ids;
  * an ISO 3166-1 table, to turn those numeric ids into the alpha-2 codes
    the IP-to-country database speaks.

Usage (needs network access - run it on CT210, not the Proxmox host):
    backend/.venv/bin/python deploy/generate_world_map.py
"""

import json
import sys
import urllib.request
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_OUTPUT = _REPO_ROOT / "frontend" / "src" / "lib" / "worldMap.ts"

_TOPOJSON_URL = "https://cdn.jsdelivr.net/npm/world-atlas@2/countries-110m.json"
_ISO_URL = (
    "https://raw.githubusercontent.com/lukes/ISO-3166-Countries-with-Regional-Codes"
    "/master/all/all.json"
)

# Equirectangular ("plate carrée"): longitude maps straight to x and
# latitude straight to y. It distorts area badly near the poles, which
# would matter for a choropleth of *densities* - but this map colours
# discrete countries by a session count, so no area is ever being compared
# by eye. In exchange the projection is two multiplications, which is what
# lets the browser draw the map with no projection library at all.
_WIDTH = 1000.0
_HEIGHT = 500.0

# Coordinates are rounded to this many decimals. At 1000px wide, 0.1px is
# already finer than a pixel on any screen, and rounding roughly halves
# the generated file.
_PRECISION = 1

# Rings smaller than this (in projected square units) are dropped. Removes
# the long tail of one-pixel islands that cost bytes and draw nothing.
_MIN_RING_AREA = 0.6

# Natural Earth draws three territories that ISO 3166-1 has no alpha-2 code
# for. Left unmapped they become white holes in the middle of the map,
# which reads as a rendering bug. Mapped here to whatever the IP-to-country
# databases already attribute their address space to, so the shape agrees
# with the data that will colour it: the two de-facto states fold into the
# recognised country, and Kosovo gets XK - not an ISO code, but the
# user-assigned one that db-ip and everyone else uses for it.
_NAME_OVERRIDES = {
    "N. Cyprus": "CY",
    "Somaliland": "SO",
    "Kosovo": "XK",
}


def _fetch_json(url: str):
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def _decode_arcs(topology: dict) -> list[list[tuple[float, float]]]:
    """Undo TopoJSON's quantised delta encoding into absolute lon/lat."""
    scale = topology["transform"]["scale"]
    translate = topology["transform"]["translate"]
    decoded = []
    for arc in topology["arcs"]:
        x = y = 0
        points = []
        for dx, dy in arc:
            x += dx
            y += dy
            points.append((x * scale[0] + translate[0], y * scale[1] + translate[1]))
        decoded.append(points)
    return decoded


def _project(lon: float, lat: float) -> tuple[float, float]:
    return ((lon + 180.0) / 360.0 * _WIDTH, (90.0 - lat) / 180.0 * _HEIGHT)


def _ring_lonlat(arc_indices: list[int], arcs: list[list[tuple[float, float]]]):
    points: list[tuple[float, float]] = []
    for index in arc_indices:
        # A negative index means "this arc, reversed" - encoded as the
        # ones' complement so that arc 0 can still be reversed.
        arc = arcs[~index][::-1] if index < 0 else arcs[index]
        # Consecutive arcs share their join point; dropping the duplicate
        # keeps the path from emitting the same coordinate twice.
        points.extend(arc[1:] if points else arc)
    return points


def _unwrap_antimeridian(points: list[tuple[float, float]]):
    """Make longitudes continuous across the 180th meridian.

    Russia's far east and Fiji straddle the antimeridian, so their rings
    contain a step from about +179 to about -179. Projected naively that
    step is not a border crossing but a line all the way back across the
    map - which is exactly the horizontal streak this fixes.

    Walking the ring and carrying a +/-360 offset turns that step back
    into the one-degree step it really is. The ring then runs past the
    edge of the map (e.g. 20 to 190 degrees), which the caller handles by
    also drawing a copy shifted a full turn.
    """
    unwrapped = [points[0]]
    offset = 0.0
    for previous, current in zip(points, points[1:]):
        delta = current[0] - previous[0]
        if delta > 180:
            offset -= 360.0
        elif delta < -180:
            offset += 360.0
        unwrapped.append((current[0] + offset, current[1]))
    return unwrapped


def _ring_variants(points: list[tuple[float, float]]):
    """Projected copies of a ring: the ring itself, plus a wrapped twin.

    A ring that now extends past +180 has territory that belongs on the
    left-hand edge of the map, and vice versa. Rather than clip it by
    hand, the whole ring is drawn a second time a full turn away and the
    SVG viewport does the clipping - the part that belongs on screen
    lands on screen, the rest falls outside and is never rasterised.
    """
    longitudes = [lon for lon, _ in points]
    variants = [points]
    if max(longitudes) > 180.0:
        variants.append([(lon - 360.0, lat) for lon, lat in points])
    if min(longitudes) < -180.0:
        variants.append([(lon + 360.0, lat) for lon, lat in points])
    return [[_project(lon, lat) for lon, lat in variant] for variant in variants]


def _ring_area(points: list[tuple[float, float]]) -> float:
    """Absolute shoelace area, used only to decide what is too small to draw."""
    total = 0.0
    for i in range(len(points)):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def _path_for(rings: list[list[tuple[float, float]]]) -> str:
    parts = []
    for ring in rings:
        if len(ring) < 3 or _ring_area(ring) < _MIN_RING_AREA:
            continue
        coords = [
            f"{round(x, _PRECISION):g},{round(y, _PRECISION):g}" for x, y in ring
        ]
        parts.append(f"M{coords[0]}L{'L'.join(coords[1:])}Z")
    return "".join(parts)


def main() -> None:
    print(f"fetching {_TOPOJSON_URL}")
    topology = _fetch_json(_TOPOJSON_URL)
    print(f"fetching {_ISO_URL}")
    iso_records = _fetch_json(_ISO_URL)

    numeric_to_alpha2 = {}
    alpha2_to_name = {}
    for record in iso_records:
        numeric = record.get("country-code")
        alpha2 = record.get("alpha-2")
        if not numeric or not alpha2:
            continue
        # Natural Earth stores the numeric code without leading zeros in
        # some builds and with them in others; normalise to int.
        numeric_to_alpha2[int(numeric)] = alpha2
        alpha2_to_name[alpha2] = record.get("name", alpha2)

    arcs = _decode_arcs(topology)
    geometries = topology["objects"]["countries"]["geometries"]

    paths: dict[str, str] = {}
    unmatched = []
    for geometry in geometries:
        shape_name = geometry.get("properties", {}).get("name", "")
        try:
            alpha2 = numeric_to_alpha2[int(geometry["id"])]
        except (KeyError, TypeError, ValueError):
            alpha2 = _NAME_OVERRIDES.get(shape_name)
            if alpha2 is None:
                unmatched.append(shape_name or geometry.get("id"))
                continue
            alpha2_to_name.setdefault(alpha2, shape_name)

        if geometry["type"] == "Polygon":
            raw_rings = [_ring_lonlat(part, arcs) for part in geometry["arcs"]]
        elif geometry["type"] == "MultiPolygon":
            raw_rings = [
                _ring_lonlat(part, arcs)
                for polygon in geometry["arcs"]
                for part in polygon
            ]
        else:
            continue

        rings = [
            projected
            for raw in raw_rings
            if len(raw) >= 3
            for projected in _ring_variants(_unwrap_antimeridian(raw))
        ]

        path = _path_for(rings)
        if not path:
            continue
        # Natural Earth splits a few countries across several geometries;
        # concatenating keeps them one fill rather than the last one
        # silently replacing the rest.
        paths[alpha2] = paths.get(alpha2, "") + path
        # Prefer Natural Earth's own name where ISO's differs wildly
        # ("Russian Federation" vs "Russia") - the shorter one reads
        # better in a tooltip.
        ne_name = geometry.get("properties", {}).get("name")
        if ne_name and len(ne_name) < len(alpha2_to_name.get(alpha2, "")):
            alpha2_to_name[alpha2] = ne_name

    if unmatched:
        print(f"note: {len(unmatched)} shape(s) had no ISO alpha-2 code: {unmatched}")

    names = {code: alpha2_to_name[code] for code in sorted(paths)}

    _OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with open(_OUTPUT, "w") as out:
        out.write(
            "/**\n"
            " * GENERATED by deploy/generate_world_map.py - do not hand-edit.\n"
            " *\n"
            " * Country outlines as SVG path strings, already projected\n"
            " * (equirectangular) into a %g x %g viewBox, keyed by ISO 3166-1\n"
            " * alpha-2 - the same codes the IP-to-country lookup returns, so a\n"
            " * count from the API indexes straight into a shape.\n"
            " *\n"
            " * Source: Natural Earth 110m admin-0 (public domain) via\n"
            " * world-atlas; names from the ISO 3166-1 table.\n"
            " */\n" % (_WIDTH, _HEIGHT)
        )
        out.write(f"export const WORLD_WIDTH = {_WIDTH:g};\n")
        out.write(f"export const WORLD_HEIGHT = {_HEIGHT:g};\n\n")
        out.write("export const COUNTRY_NAMES: Record<string, string> = ")
        out.write(json.dumps(names, indent=0, ensure_ascii=False).replace("\n", ""))
        out.write(";\n\n")
        out.write("export const COUNTRY_PATHS: Record<string, string> = {\n")
        for code in sorted(paths):
            out.write(f'  {code}: "{paths[code]}",\n')
        out.write("};\n")

    size_kb = _OUTPUT.stat().st_size / 1024
    print(f"wrote {_OUTPUT} - {len(paths)} countries, {size_kb:.0f} kB")


if __name__ == "__main__":
    sys.exit(main())
