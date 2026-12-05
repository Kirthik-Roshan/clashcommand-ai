"""Home Village camp limits and regular war troop housing costs."""

from ..contracts.game import BuildingObservation
from ..contracts.runs import ArmyCapacity, BattleInventory

# https://clash-of-clans.1337wiki.com/army-camp-home-village/
# TH19: https://wiki.clashperk.com/army/army-camp
CAMP_LIMITS = dict(enumerate(
    (20, 30, 70, 80, 135, 150, 200, 200, 220, 240, 260, 280, 300, 300, 320, 320, 340, 352, 352), 1,
))

# Use a clearly labeled reference army when neither Town Hall is known.
REFERENCE_TOWN_HALL = 13

# (Minimum Town Hall for unlock, housing per troop).
# https://clash-of-clans.1337wiki.com/troops/
TROOPS = {
    "Barbarian": (1, 1), "Archer": (1, 1), "Giant": (2, 5), "Goblin": (2, 1),
    "Wall Breaker": (3, 2), "Balloon": (4, 5), "Wizard": (5, 4), "Healer": (6, 14),
    "Dragon": (7, 20), "Minion": (7, 2), "Hog Rider": (7, 5), "P.E.K.K.A": (8, 25),
    "Valkyrie": (8, 8), "Golem": (8, 30), "Baby Dragon": (9, 10), "Witch": (9, 12),
    "Lava Hound": (9, 30), "Miner": (10, 6), "Bowler": (10, 6), "Electro Dragon": (11, 30),
    "Ice Golem": (11, 15), "Yeti": (12, 18), "Headhunter": (12, 6),
    "Dragon Rider": (13, 25), "Apprentice Warden": (13, 20), "Electro Titan": (14, 32),
    "Druid": (14, 16), "Root Rider": (15, 20), "Furnace": (15, 18), "Thrower": (16, 16),
    "Ruin Witch": (16, 26), "Meteor Golem": (17, 40),
}


def resolve_capacity(inventory: BattleInventory, observations: list[BuildingObservation]) -> ArmyCapacity:
    readings = {item.town_hall_level for item in observations if item.building_id == "town-hall"
                and item.position is not None and item.confidence >= .8 and item.town_hall_level in CAMP_LIMITS}
    enemy = readings.pop() if len(readings) == 1 else None
    if inventory.player_town_hall is not None:
        level, source = inventory.player_town_hall, "player"
    elif enemy is not None:
        level, source = enemy, "enemy"
    elif not inventory.troops:
        level, source = REFERENCE_TOWN_HALL, "reference"
    else:
        level, source = None, "unknown"
    return ArmyCapacity(enemy_town_hall=enemy, planning_town_hall=level, max_troop_housing=CAMP_LIMITS.get(level),
                        source=source)


def troop_spaces(town_hall: int | None) -> dict[str, int]:
    return {name: spaces for name, (unlock, spaces) in TROOPS.items() if town_hall is not None and unlock <= town_hall}


def housing_used(army: dict[str, int], slots: dict[str, int]) -> int | None:
    if not army or any(name not in slots for name in army):
        return None
    return sum(slots[name] * count for name, count in army.items())
