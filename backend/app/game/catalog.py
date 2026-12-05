from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from ..contracts.game import Contract, Count, Identifier, SlotKind, Version

FIXTURE_DATA = Path(__file__).resolve().parents[3] / "data" / "fixtures"
MIN_VISIBLE_CONFIDENCE = 0.65


class Catalog(Contract):
    version: Identifier
    source: Literal["fixture", "verified", "manual"]
    source_ref: Identifier


class BattleCatalog(Catalog):
    troop_slots: dict[Identifier, Version | None]
    spell_slots: dict[Identifier, Version | None]


def load_fixture_battle_catalog() -> BattleCatalog:
    return BattleCatalog.model_validate_json((FIXTURE_DATA / "battle-catalog.json").read_text(encoding="utf-8"))


class UpgradeSpec(Contract):
    target_id: Identifier
    from_level: Version
    to_level: Version
    slot_kind: SlotKind
    duration_seconds: Version
    cost: dict[Identifier, Count]
    prerequisites: dict[Identifier, Version] = Field(default_factory=dict)
    hero: bool = False

    @model_validator(mode="after")
    def increases_level(self) -> "UpgradeSpec":
        if self.to_level <= self.from_level:
            raise ValueError("to_level must exceed from_level")
        return self


class UpgradeCatalog(Catalog):
    upgrades: dict[Identifier, UpgradeSpec]


def load_fixture_upgrade_catalog() -> UpgradeCatalog:
    return UpgradeCatalog.model_validate_json((FIXTURE_DATA / "upgrade-catalog.json").read_text(encoding="utf-8"))
