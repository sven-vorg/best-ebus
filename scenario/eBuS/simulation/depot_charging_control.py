"""
Block the charging at the depots until all buses have left, then restore it.

The functions work on an already running simulation, i.e. the caller has to call traci.start() first.
Starting, stepping to the end and closing the simulation is the job of simulation.run_simulation.
"""
import logging
import os
import sys
from pathlib import Path

from lxml import etree

# prefer the tools of the own SUMO build (with the stationary energy storage) over installed packages
sys.path.insert(0, os.path.join(os.environ["SUMO_HOME"], "tools"))
try:
    import libsumo as traci
except ImportError:
    import traci

logger = logging.getLogger(__name__)

DEPOT_PREFIX = "cd_"


def bus_ids(vehicles_file: Path) -> set[str]:
    """IDs of all buses in the vehicle file."""
    return {vehicle.get("id") for vehicle in etree.parse(str(vehicles_file)).iter("vehicle")}


def block_depot_charging(prefix: str = DEPOT_PREFIX) -> dict[str, float]:
    """Set the charging power of all depot charging stations to 0 and return the original values."""
    original = {}
    for cs in traci.chargingstation.getIDList():
        if cs.startswith(prefix):
            original[cs] = traci.chargingstation.getChargingPower(cs)
            traci.chargingstation.setChargingPower(cs, 0)
    return original


def restore_depot_charging(original: dict[str, float]) -> None:
    for cs, power in original.items():
        traci.chargingstation.setChargingPower(cs, power)


def _step_until_buses_left(buses: set[str], seed: int) -> None:
    """Step the running simulation until every bus has left (or the simulation ends)."""
    end = traci.simulation.getEndTime()
    departed, left = set(), set()
    while left != buses and traci.simulation.getTime() < end:
        traci.simulationStep()
        departed |= buses.intersection(traci.simulation.getDepartedIDList())
        left |= buses.intersection(traci.simulation.getStopEndingVehiclesIDList())
        # departed buses that are no longer in the network (arrived, removed, teleported, ...)
        left |= departed.difference(traci.vehicle.getIDList())

    if left != buses:
        missing = buses - left
        logger.warning("Seed %s: %s buses never counted as left, e.g. %s; never departed: %s",
                       seed, len(missing), sorted(missing)[:5], len(buses - departed))


def block_until_buses_left(buses: set[str], seed: int) -> float:
    """Block the depot charging, step the simulation until every bus has left (or the simulation ends)
    and restore the charging. Returns the simulation time [s] at which the charging was restored."""
    original = block_depot_charging()
    logger.info("Seed %s: blocked charging at %s depot charging stations until %s buses have left.",
                seed, len(original), len(buses))

    _step_until_buses_left(buses, seed)
    restored_at = traci.simulation.getTime()

    restore_depot_charging(original)
    logger.info("Seed %s: restored charging at %s depot charging stations as %s buses have left.",
                seed, len(original), len(buses))
    return restored_at
