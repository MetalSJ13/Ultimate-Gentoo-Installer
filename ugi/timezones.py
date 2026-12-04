"""Timezone lookup for the guided menu: forgiving about case, spaces and
city-only input, with suggestions when nothing matches."""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path

from . import config

# Not timezones: data files and alternate trees inside /usr/share/zoneinfo
SKIP_TOP = {"posix", "right", "posixrules", "localtime", "Factory", "SECURITY"}
SKIP_NAMES = {"leapseconds", "leap-seconds.list", "tzdata.zi", "zone.tab", "zone1970.tab",
              "zonenow.tab", "iso3166.tab", "posixrules"}


def list_zones(zoneinfo: Path) -> list[str]:
    """All timezone names under zoneinfo, e.g. 'America/Chicago', 'UTC'."""
    if not zoneinfo.is_dir():
        return []
    zones = []
    for path in zoneinfo.rglob("*"):
        rel = path.relative_to(zoneinfo)
        if rel.parts[0] in SKIP_TOP or path.name in SKIP_NAMES or "." in path.name:
            continue
        if path.is_file():
            zones.append(rel.as_posix())
    return sorted(zones)


@dataclass
class Lookup:
    zone: str | None             # canonical name if found
    suggestions: list[str]

    def error(self, typed: str) -> str | None:
        if self.zone:
            return None
        if self.suggestions:
            return f"Unknown timezone {typed!r}. Did you mean: {', '.join(self.suggestions)}?"
        return f"Unknown timezone {typed!r}. Use a form like America/Chicago or Europe/Berlin."


def _norm(name: str) -> str:
    return name.strip().replace(" ", "_").lower()


def resolve(typed: str, zones: list[str]) -> Lookup:
    """Match typed text to a timezone name.

    Accepts any capitalization, spaces instead of underscores
    ('america/new york'), and a city alone ('Chicago') when it is unambiguous.
    Without a zone list (no zoneinfo on this system) only the format is checked.
    """
    text = typed.strip().replace(" ", "_")
    if not text:
        return Lookup(None, [])
    if not zones:
        ok = bool(config.TIMEZONE_RE.match(text)) and ".." not in text
        return Lookup(text if ok else None, [])

    by_norm = {_norm(z): z for z in zones}
    key = _norm(text)
    if key in by_norm:
        return Lookup(by_norm[key], [])

    # City alone, e.g. "chicago" or "buenos aires"
    city_matches = [z for z in zones if _norm(z.rsplit("/", 1)[-1]) == key]
    if len(city_matches) == 1:
        return Lookup(city_matches[0], [])
    if city_matches:
        return Lookup(None, city_matches[:5])

    close = difflib.get_close_matches(key, list(by_norm), n=5, cutoff=0.6)
    if not close:  # try against city names only
        cities = {_norm(z.rsplit("/", 1)[-1]): z for z in zones}
        close_cities = difflib.get_close_matches(key, list(cities), n=5, cutoff=0.6)
        return Lookup(None, [cities[c] for c in close_cities])
    return Lookup(None, [by_norm[c] for c in close])
