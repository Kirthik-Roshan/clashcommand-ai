from pathlib import Path
from typing import Literal

from ..contracts.game import Contract, Identifier, Version

FIXTURE_DATA = Path(__file__).resolve().parents[3] / "data" / "fixtures"
MIN_VISIBLE_CONFIDENCE = 0.65


class BattleCatalog(Contract):
    version: Identifier
    source: Literal["fixture", "verified"]
    source_ref: Identifier
    troop_slots: dict[Identifier, Version | None]
    spell_slots: dict[Identifier, Version | None]


def load_fixture_battle_catalog() -> BattleCatalog:
    return BattleCatalog.model_validate_json((FIXTURE_DATA / "battle-catalog.json").read_text(encoding="utf-8"))
