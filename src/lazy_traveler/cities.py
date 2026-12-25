"""Starting-city autocomplete (docs/UI.md, U4). The ~105 starting cities are held in memory."""

import json
import sqlite3
from dataclasses import dataclass

from lazy_traveler.geo import norm

COUNTRY_NAMES = {"IT": "Italy"}
MAX_SUGGESTIONS = 8


@dataclass(frozen=True)
class Origin:
    id: str
    name_en: str
    name_local: str
    country: str
    operators: int
    names: tuple[str, ...]  # normalised name_en and name_local
    aliases: tuple[str, ...]  # normalised aliases

    @property
    def detail(self) -> str:
        country = COUNTRY_NAMES.get(self.country, self.country)
        return f"{self.name_local}, {country}" if self.name_local != self.name_en else country


class Origins:
    def __init__(self, origins: list[Origin]) -> None:
        self.all = origins
        self.by_id = {o.id: o for o in origins}

    @classmethod
    def load(cls, con: sqlite3.Connection) -> "Origins":
        rows = con.execute(
            "SELECT c.id, c.name_en, c.name_local, c.aliases, c.country, count(DISTINCT ol.operator) AS ops "
            "FROM city c LEFT JOIN operator_location ol ON ol.city_id = c.id "
            "WHERE c.is_origin = 1 GROUP BY c.id"
        )
        out = []
        for r in rows:
            names = tuple(dict.fromkeys((norm(r["name_en"]), norm(r["name_local"]))))
            aliases = tuple(n for n in dict.fromkeys(map(norm, json.loads(r["aliases"]))) if n not in names)
            out.append(Origin(r["id"], r["name_en"], r["name_local"], r["country"], r["ops"], names, aliases))
        return cls(out)

    def suggest(self, text: str, limit: int = MAX_SUGGESTIONS) -> list[Origin]:
        """Exact name, then names starting with the text, then aliases starting with it, then names
        containing it; within each, cities served by more operators first."""
        q = norm(text)
        if not q:
            return []
        ranked = []
        for o in self.all:
            if q in o.names:
                rank = 0
            elif any(n.startswith(q) for n in o.names):
                rank = 1
            elif any(a.startswith(q) for a in o.aliases):
                rank = 2
            elif any(q in n for n in o.names):
                rank = 3
            else:
                continue
            ranked.append((rank, -o.operators, o.name_en, o))
        return [x[3] for x in sorted(ranked)[:limit]]

    def find(self, text: str) -> Origin | None:
        """The starting city a submitted name means: an exact name or alias, else the only suggestion."""
        q = norm(text)
        exact = [o for o in self.all if q in o.names or q in o.aliases]
        if len(exact) == 1:
            return exact[0]
        hits = self.suggest(text, limit=2)
        return hits[0] if len(hits) == 1 else None
