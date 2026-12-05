from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field, StringConstraints

from .contracts.game import Contract, Count, Slot, TimeWindow, TownHallLevel, Version, VillageState
from .game.catalog import UpgradeCatalog, UpgradeSpec
from .game.upgrades import VILLAGE_HORIZON

Resource = Literal["gold", "elixir", "dark-elixir"]
UpgradeKind = Literal["building", "hero", "research"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=48)]


class VillageSuggestion(Contract):
    name: Name
    kind: UpgradeKind
    reason: Annotated[str, Field(min_length=1, max_length=180)]


class VillageReading(Contract):
    home_village: bool
    town_hall: TownHallLevel | None = None
    balances: dict[Resource, Count] = Field(default_factory=dict)
    free_builders: Annotated[int, Field(strict=True, ge=0, le=6)] | None = None
    suggestions: list[VillageSuggestion] = Field(default_factory=list, max_length=8)


class ConfirmedUpgrade(Contract):
    name: Name
    kind: UpgradeKind
    level: Annotated[Version, Field(le=200)]
    resource: Resource
    cost: Annotated[Version, Field(le=100_000_000)]
    duration_minutes: Annotated[Version, Field(le=60 * 24 * 30)]


class VillagePlanningInput(Contract):
    balances: dict[Resource, Count]
    free_builders: Annotated[int, Field(strict=True, ge=0, le=6)]
    lab_ready: bool
    cwl: bool
    upgrades: list[ConfirmedUpgrade] = Field(min_length=1, max_length=12)

    def snapshot(self, now: datetime) -> tuple[VillageState, UpgradeCatalog]:
        slots = [Slot(id=f"builder-{index + 1}", kind="builder", available_at=now)
                 for index in range(self.free_builders)]
        if self.lab_ready:
            slots.append(Slot(id="lab-1", kind="lab", available_at=now))
        names, levels, upgrades = {}, {}, {}
        for index, item in enumerate(self.upgrades, start=1):
            key = f"upgrade-{index}"
            names[key] = item.name
            levels[key] = item.level
            upgrades[key] = UpgradeSpec(
                target_id=key, from_level=item.level, to_level=item.level + 1,
                slot_kind="lab" if item.kind == "research" else "builder", hero=item.kind == "hero",
                duration_seconds=item.duration_minutes * 60, cost={item.resource: item.cost},
            )
        village = VillageState(
            id=uuid4().hex, version=1, source="manual", as_of=now, balances=self.balances,
            slots=slots, target_levels=levels, candidate_ids=list(upgrades), required_hero_ids=[],
            war_status="none", cwl_windows=cwl_windows(now) if self.cwl else [], upgrade_names=names,
        )
        return village, UpgradeCatalog(version="player-confirmed-v1", source="manual",
                                       source_ref="in-game-upgrade-screen", upgrades=upgrades)


def cwl_windows(now: datetime) -> list[TimeWindow]:
    # Supercell describes two signup days, initial preparation, and up to seven battle days.
    # https://support.supercell.com/clash-of-clans/en/articles/about-cwl-3.html
    # https://support.supercell.com/clash-of-clans/en/articles/cwl-week-of-wars.html
    # Protect days 1–10 UTC as a planning buffer. Actual clan matchmaking can shift the dates.
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    windows = []
    while start < now + VILLAGE_HORIZON:
        end = start + timedelta(days=10)
        if end > now:
            windows.append(TimeWindow(start=start, end=end))
        start = (start + timedelta(days=32)).replace(day=1)
    return windows
