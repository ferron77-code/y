"""Settings and query sets, loaded from settings.toml and query_sets.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Query:
    id: str
    text: str
    country: str


@dataclass
class QuerySet:
    name: str
    category: str
    queries: list[Query]
    enabled: bool = True
    price_band_low: float | None = None
    price_band_high: float | None = None
    price_band_source: str = ""
    max_per_country: int | None = None
    selection_size: int | None = None
    seed_brands: list[str] = field(default_factory=list)
    pin_domains: list[str] = field(default_factory=list)
    block_domains: list[str] = field(default_factory=list)
    exclude_domains: list[str] = field(default_factory=list)


@dataclass
class Settings:
    db_path: Path
    runs_dir: Path
    search_limit: int
    selection_size: int
    max_per_country: int
    new_per_refresh: int
    max_pages_per_supplier: int
    map_search: str
    respect_robots: bool
    batch_timeout: float
    exclude_domains: list[str]
    thresholds: dict
    query_sets: dict[str, QuerySet]

    def query_set(self, name: str) -> QuerySet:
        if name not in self.query_sets:
            known = ", ".join(sorted(self.query_sets)) or "none"
            raise SystemExit(f"No query set named {name!r}. Known: {known}")
        return self.query_sets[name]

    def selection_size_for(self, qs: QuerySet) -> int:
        return qs.selection_size or self.selection_size

    def max_per_country_for(self, qs: QuerySet) -> int:
        return qs.max_per_country or self.max_per_country

    def exclude_for(self, qs: QuerySet) -> list[str]:
        """Global exclusions first, in their listed order (it decides which 20 go to
        Spidra), then the query set's own."""
        return list(dict.fromkeys([*self.exclude_domains, *qs.exclude_domains]))


def _resolve(base: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else base / path


def load_query_sets(path: Path) -> dict[str, QuerySet]:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    sets = {}
    for name, body in raw.items():
        queries = [Query(*q) for q in body.get("queries", [])]
        if not queries:
            raise SystemExit(f"Query set {name!r} has no queries.")
        sets[name] = QuerySet(
            name=name,
            category=body.get("category", name),
            queries=queries,
            enabled=body.get("enabled", True),
            price_band_low=body.get("price_band_low"),
            price_band_high=body.get("price_band_high"),
            price_band_source=body.get("price_band_source", ""),
            max_per_country=body.get("max_per_country"),
            selection_size=body.get("selection_size"),
            seed_brands=list(body.get("seed_brands", [])),
            pin_domains=list(body.get("pin_domains", [])),
            block_domains=list(body.get("block_domains", [])),
            exclude_domains=list(body.get("exclude_domains", [])),
        )
    return sets


def load_settings(
    settings_path: Path | None = None, query_sets_path: Path | None = None
) -> Settings:
    settings_path = settings_path or ROOT / "settings.toml"
    query_sets_path = query_sets_path or ROOT / "query_sets.toml"
    raw = tomllib.loads(settings_path.read_text(encoding="utf-8"))
    base = settings_path.parent
    storage, pipe = raw.get("storage", {}), raw.get("pipeline", {})
    return Settings(
        db_path=_resolve(base, storage.get("db_path", "data/suppliers.sqlite")),
        runs_dir=_resolve(base, storage.get("runs_dir", "data/runs")),
        search_limit=pipe.get("search_limit", 20),
        selection_size=pipe.get("selection_size", 12),
        max_per_country=pipe.get("max_per_country", 4),
        new_per_refresh=pipe.get("new_per_refresh", 4),
        max_pages_per_supplier=pipe.get("max_pages_per_supplier", 3),
        map_search=pipe.get("map_search", "contact about"),
        respect_robots=pipe.get("respect_robots", True),
        batch_timeout=float(pipe.get("batch_timeout_seconds", 900)),
        exclude_domains=list(pipe.get("exclude_domains", [])),
        thresholds=dict(raw.get("thresholds", {})),
        query_sets=load_query_sets(query_sets_path),
    )


def load_env_file(path: Path | None = None) -> None:
    """Read KEY=value lines from .env into the environment, without overriding
    anything already set. Keeps the Spidra key out of code and out of git."""
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)
