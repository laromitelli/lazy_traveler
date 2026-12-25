"""Where the data files live (LT_DATA_DIR, default ./data)."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DataPaths:
    root: Path

    @property
    def raw(self) -> Path:
        return self.root / "raw"

    @property
    def operators(self) -> Path:
        return self.raw / "operators"

    @property
    def curated(self) -> Path:
        return self.root / "curated"

    @property
    def review(self) -> Path:
        return self.root / "REVIEW.md"
