from typing import Literal
from uuid import uuid4

from pydantic import Field

from .contracts.game import Contract, Count, Identifier, PlayerProfile, Slot, TimeWindow, VillageState


class DemoVillageSettings(Contract):
    gold: Count
    elixir: Count
    builder_count: int = Field(strict=True, ge=0, le=6)
    lab_ready: bool
    candidate_ids: list[Identifier] = Field(max_length=20)
    war_status: Literal["unknown", "none", "scheduled"]
    war_window: TimeWindow | None = None

    def snapshot(self, fixture: VillageState) -> VillageState:
        slots = [
            Slot(id=f"builder-{index + 1}", kind="builder", available_at=fixture.as_of)
            for index in range(self.builder_count)
        ]
        if self.lab_ready:
            slots.append(Slot(id="lab-1", kind="lab", available_at=fixture.as_of))
        ranked = list(dict.fromkeys(self.candidate_ids))
        if set(ranked) - set(fixture.candidate_ids):
            raise ValueError("Choose upgrade candidates from the training catalog.")
        return VillageState(
            id=f"demo-village-{uuid4().hex}", version=1, source="fixture", as_of=fixture.as_of,
            balances=fixture.balances | {"gold": self.gold, "elixir": self.elixir}, slots=slots,
            target_levels=fixture.target_levels, candidate_ids=ranked, required_hero_ids=fixture.required_hero_ids,
            war_status=self.war_status, war_window=self.war_window,
        )


class DemoArmySettings(Contract):
    troop_capacity: int = Field(strict=True, ge=1, le=100)
    spell_capacity: int = Field(strict=True, ge=0, le=100)
    troop_unlocked: bool = True
    hero_available: bool = False

    def snapshot(self, fixture: PlayerProfile) -> PlayerProfile:
        return PlayerProfile(
            id=f"demo-profile-{uuid4().hex}", version=1, source="fixture", as_of=fixture.as_of,
            troop_capacity=self.troop_capacity, spell_capacity=self.spell_capacity,
            troop_levels=fixture.troop_levels if self.troop_unlocked else {},
            spell_levels=fixture.spell_levels, available_hero_ids=fixture.available_hero_ids if self.hero_available else [],
        )
