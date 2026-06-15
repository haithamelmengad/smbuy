"""Fund data access behind a swappable repository interface.

The pipeline depends only on the FundRepository protocol, never on where the
funds come from. v1 ships SeedFileRepository (loads funds.json). In production
this is replaced — behind the SAME interface — with a licensed provider feed
(PitchBook, Preqin, Sourcescrub, Grata, Axial) or compiled fund-site data.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol, runtime_checkable

from schema import FundProfile

SEED_PATH = Path(__file__).parent / "funds.json"


@runtime_checkable
class FundRepository(Protocol):
    """Source of fund mandates. Production swaps the implementation, not the API."""

    def get_all(self) -> list[FundProfile]:
        """Return every fund in the universe."""
        ...


class SeedFileRepository:
    """Loads funds from a local JSON seed file.

    This is an ILLUSTRATIVE seed for the prototype. Mandate details, especially
    EBITDA ranges, are approximate and must be validated or replaced with a
    licensed feed before any real use. To go to production, implement a new
    class with the same get_all() signature and point the CLI at it.
    """

    def __init__(self, path: Path | str = SEED_PATH) -> None:
        self._path = Path(path)

    def get_all(self) -> list[FundProfile]:
        with self._path.open(encoding="utf-8") as handle:
            raw = json.load(handle)
        return [FundProfile.model_validate(item) for item in raw]
