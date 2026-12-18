# Energy Storage System and PV at the charging stations

Every charging station can have a stationary energy storage (ESS) and a PV installation. Both are simulated **inside SUMO**, by the project's own SUMO build (`MSStationaryEnergyStorage`, `MSEnergySourcePV`; *SUMO_HOME* must point to it). The pipeline only configures them: per seed it writes a stations file whose `<chargingStation>` elements carry the storage and PV values as `<param>` children. SUMO then charges and discharges the storage with the PV energy, the grid and the buses during the simulation and writes the result to the *ses* output.

(An earlier version computed the storage afterwards in Python from the charging output, *energy_storage_system/*; that package no longer exists.)

## The stations file
*postprocessing/build_charging_stations.py* (`ChargingStations`) writes *seed_stations/e<days>_stations_<seed>.add.xml* in the scenario's SUMO folder, one per seed, because the PV values differ by seed. Each job loads its seed's file in place of *e_stations.add.xml* of the sumocfg.

A charging station at a bus stop, as written:

```xml
<chargingStation id="cs_agg_9633_0_9633_1" name="..._Charger" lane="..." startPos="..." endPos="..."
                 power="250000" totalPower="1000000" efficiency="0.95" chargeInTransit="false"
                 friendlyPos="true" parkingLength="14.00" chargeDelay="21" coordinates="lon,lat" area="...">
    <param key="ses.maximumStorageCapacity" value="..."/>
    <param key="ses.stateOfChargeStartUp" value="0.2"/>
    <param key="ses.drawTarget" value="0.2"/>
    <param key="ses.drawPower" value="50000"/>
    <param key="pv.energyValueList" value="0 0 ... 812.4 ..."/>
    <param key="pv.timeFrame" value="3600"/>
</chargingStation>
```

| | Bus stop station (`cs_<bus stop id>`) | Depot station (`cd_<depot>_01`) |
|---|---|---|
| Position | the bus stop's lane and positions | fixed lanes in *station_id_matching.py* (`DEPOTS`) |
| `power` (per bus) | `chargingstation_power` | 150 kW, or 0 with `allow_depot_charging = false` |
| `totalPower` | `power` × `total_power_factor` | `power` × `depot_total_power_factor` |
| `chargeDelay` | 21 s | none |
| `efficiency` | 0.95 | 0.95 |

## Storage and PV parameters

| Param | Unit | Value | Meaning |
|---|---|---|---|
| `ses.maximumStorageCapacity` | Wh | see below | Capacity; its presence enables the storage |
| `ses.stateOfChargeStartUp` | fraction 0–1 | `start_soc` | State of charge at the start |
| `ses.drawTarget` | fraction 0–1 | `grid_charge_max_soc` | Below this state of charge the storage draws from the grid |
| `ses.drawPower` | W | `grid_charge_power` × 1000 | Power of that grid draw |
| `pv.energyValueList` | Wh per time frame | hourly PV values × `pv_factor` | PV energy, space separated; value *k* covers the time (*k* × frame, (*k* + 1) × frame] |
| `pv.timeFrame` | s | 3600 | Length of one PV value |

The config keys are those of `[energy_storage_system]`, see [Scenario configuration](./ebus_scenario_config_doc.md).

**Capacity** of a station:

1. `ess_capacity` (Wh), if set: the same for every station.
2. Otherwise `ess_factor` × the station's PV peak power (kWp) × 1000, i.e. `ess_factor` kWh per kWp. Stations without PV (no area, no coordinates or below 1 kWp) get no storage.
3. Without both: no storage, except that a station with PV gets a storage of capacity 0, because SUMO uses a PV source only together with a storage; the PV energy is then used directly.

**PV values**: for every station with PV, the 24 hourly values of each of the seed's PV dates, in simulation order (`24 × days` values; day *i* of the simulation uses the seed's date *i*), see [PV estimation](./pv_estimation_doc.md). With `pv_factor = 0` the stations get no PV values at all; the peak power for `ess_factor` then comes from the station area by the same rule as the stored PV data.

## Output
SUMO writes the storage results per seed as *<seed>_multirun_ses.parquet* (`stationary-energy-storage-output` in the sumocfg), next to the charging station output *<seed>_multirun_chargingstations.parquet*. After merging they are the tables `multirun_ses` and `multirun_chargingstations` of the analysis database (see [Output processing and tools](./tools_doc.md)).

Back to [Main Page](./documentation_best-ebus.md).
Next Chapter [Electric files](./electric_doc.md).
