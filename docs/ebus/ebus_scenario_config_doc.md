# Scenario / eBuS Config

A scenario is defined by one *.toml* file in *scenario/eBuS/configs/*, e.g. *configs/summer.toml*. The file name without *.toml* is the scenario's name (`summer`), used for its folders and on the command line (`python ebus_main.py summer`, see [ebus_main](./ebus_main_doc.md)). The sections follow the steps of the pipeline.

```
scenario/eBuS/configs/
    summer.toml  winter.toml  sbase.toml  wbase.toml  increased.toml  reduced.toml  gridsoc.toml
```

New scenarios are best created by copying an existing file. Keys marked *required* stop the run with an error if missing; the others have the default given.

## Main
`[main]` is currently empty.

## Heuristic Preprocessing

### Depots
There is no separate list of depots: the depots of the simulation are the depots named in *lines* (below).
New depots need to be created in netedit, and must receive a valid bus stop named "bs_{Name of Depot}", see the SUMO Docs on [bus stops](https://sumo.dlr.de/docs/Simulation/Public_Transport.html#bus_stops).
If the solution of the optimization uses the depot, its number must map to that bus stop in the "stops" section of *station_id_mapping.txt* (e.g. "1": "bs_cicerostrasse").

### Lines
`[heuristic_preprocessing.lines]`, *required*. The lines present in the simulation, with their depot and bus type. Lines must be fully supported by underlying data (routes in *berlin_bus.rou.xml*).
The depot of every line is used: together they are the depots of the simulation (see Depots).
The type (**EN** regular, **GN** articulated, **DL** double-decker bus) is for reference only and not used by the pipeline: the bus of every vehicle comes from the solution of the optimization (its *bus_type_name*), which is matched to the vType in *sumo/electric/e_type.add.xml* whose *friendly_name* param has the same value.
Structure: "Line" = ["Depot", "Type"], e.g. `M19 = ["cicerostrasse", "GN"]`.

## Heuristic Postprocessing
`[heuristic_postprocessing]`: the solution of the optimization and how its buses and charging stations are built.

| Key | | Description |
|---|---|---|
| `solution` | *required* | Name of the solution: `"base"` reads *files/postprocessing_input/base_solution.json*. |
| `soc_percentage` | *required* | State of charge (%) with which every bus starts, of the battery capacity of its vType. |
| `chargingstation_power` | *required* | Power (W) a charging station at a bus stop provides to one bus. |
| `total_power_factor` | *required* | Total power of a bus stop charging station = `chargingstation_power` × factor; determines how fast several buses charge at once. Untested for values < 1. |
| `allow_depot_charging` | default `true` | Whether the depot charging stations charge buses (150 kW per bus). `false` simulates depots without chargers. |
| `depot_total_power_factor` | default `2.0` | Total power of a depot charging station = 150 kW × factor; determines how many buses charge at a depot at the same time. |
| `offset` | optional (s) | If set, every bus leaves its depot so that it reaches its first trip `offset` seconds early (charging time at the start depot). If not set, all buses depart at 0 s. |
| `despawn_offset` | optional (s) | If set, a bus stays at its end depot for its arrival time + `despawn_offset`. If not set, it stays until a fixed time late in its day (102,599 s). |
| `inactive_stations` | optional | List of bus stop ids (e.g. `"agg_9633_0_9633_1"`) of stations chosen in the solution that are not built, e.g. to simulate a failed station. |

## Photovoltaic Storage Configuration
`[photovoltaic_storage_configuration]`

| Key | | Description |
|---|---|---|
| `month` | *required* if `pv_factor` > 0 | Month whose PV yield is simulated, as English or German name (`"august"`, `"februar"`) or number. Every seed gets its own days of that month from the years 2014–2025, one per simulated day, always the same for the same seed (see [PV estimation](./pv_estimation_doc.md)). |

## Energy Storage System
`[energy_storage_system]`: the stationary storage and the PV at the charging stations, simulated inside SUMO (see [Energy Storage System](./ess_doc.md)).

| Key | | Description |
|---|---|---|
| `ess_factor` | optional | Storage capacity of each station = `ess_factor` × its PV peak power, in kWh per kWp. Stations below 1 kWp get no storage this way. |
| `ess_capacity` | optional (Wh) | The same capacity for every station, depots included. Takes precedence over `ess_factor`. |
| `start_soc` | *required* | State of charge of every storage at the start, as a fraction (0–1) of its capacity. |
| `pv_factor` | *required* | Scales the PV energy of every station. `0` means a scenario **without PV**: no PV dates are selected and no PV data is needed. |
| `grid_charge_max_soc` | *required* | Below this fraction (0–1) of its capacity the storage draws power from the grid. |
| `grid_charge_power` | *required* (kW) | Power drawn from the grid while below `grid_charge_max_soc`. |
| `efficiency` | not used | Intended round-trip efficiency of the storage; currently not read by the pipeline. |

Without `ess_factor` and `ess_capacity` no storage is built, except a storage of capacity 0 at stations with PV, through which the PV energy is used directly.

## Vehicles
`[vehicles]`, written into every vType of the scenario's copy of *e_type.add.xml*.

| Key | | Description |
|---|---|---|
| `constant_power_intake` | *required* (W) | Constant power of the auxiliary consumers (heating, cooling, ...). |
| `energy_recuperation` | *required* | Share (0–1) of the braking energy recuperated. |

The battery capacity is a property of the vType in *e_type.add.xml* (see [Electric files](./electric_doc.md)).

## Simulation
`[simulation]`

| Key | | Description |
|---|---|---|
| `days` | *required* | Number of simulated days. The simulation ends after `days` × 86,400 s + 2 h; the bus routes, the background traffic and the PV values are extended to that length. |

## Traffic
`[traffic]`: the background traffic of BeST.

| Key | | Description |
|---|---|---|
| `source` | default `"berlin_traffic.rou.xml"` | One-day traffic file in *scenario/sumo/*. |
| `traffic_density` | default `100` | Percentage of the vehicles kept, evenly spread. |

The source is repeated for every simulated day and thinned to the density once, into *e<days>_<source>_<density>pct.rou.gz*; scenarios with the same source, days and density share that file.

## Run Simulation Seeds
`[run_simulation_seeds]`

| Key | | Description |
|---|---|---|
| `seeds` | *required* | Seeds of the simulation runs, each one simulation: space separated (`"70 67 75 65 68"`) or a range `"start:stop"` (`"0:100"`, stop excluded). The seed sets SUMO's random number generator and selects the PV days. |
| `sumocfg` | *required* | SUMO configuration in *scenario/sumo/*, e.g. `"e_berlin-bus_days.sumocfg"`. It must list the files every job replaces: *e_bus_stops.add.xml*, *e_type.add.xml*, *e_stations.add.xml* (additional files) and *e_routes.rou.xml*, *e_vehicles.rou.xml*, *berlin_traffic.rou.xml* (route files). |
| `block_depot_charging_until_departure` | default `false` | If `true`, the depot charging stations charge with 0 W until every bus has left its depot, then with their normal power. |

### Parallel runs
How many simulations run in parallel is not part of the scenario config: every seed of every scenario given to *ebus_main.py* is one job, and one job runs on one CPU. By default as many jobs run in parallel as the process has CPUs available; *--workers N* sets the number explicitly, e.g. *--workers ${SLURM_CPUS_PER_TASK}* in a Slurm script.

Next Chapter [Scenario/preprocessing](./preprocessing_doc.md).
