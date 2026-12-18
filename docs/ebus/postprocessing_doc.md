# Scenario/postprocessing

Scripts in *postprocessing* take the solution of the optimization and build from it, and from the [preprocessing](./preprocessing_doc.md) results, every SUMO input of a scenario: charging stations, vehicles, their routes over all simulated days, vehicle types and the background traffic. [ebus_main](./ebus_main_doc.md) calls them in phases 1 and 3; the files go to the scenario's SUMO folder (default *scenario/sumo/electric/<scenario>/*).

```mermaid
flowchart TB
    n0("best-ebus/"):::root
    n1("scenario/"):::folder
    n0 --> n1
    n2("eBuS/"):::folder
    n1 --> n2
    n24("postprocessing/"):::folder
    n2 --> n24
    n20["scenario_inputs.py"]:::py
    n24 --> n20
    n21["station_id_matching.py"]:::py
    n24 --> n21
    n27["build_charging_stations.py"]:::py
    n24 --> n27
    n26["build_vehicles.py"]:::py
    n24 --> n26
    n25["build_routes.py"]:::py
    n24 --> n25
    n22["build_types.py"]:::py
    n24 --> n22
    n23["extend_routes.py"]:::py
    n24 --> n23
    n28["extend_traffic.py"]:::py
    n24 --> n28
    classDef root fill:#d9e8ff,stroke:#3b6fb6,color:#111,font-weight:bold
    classDef folder fill:#eef3f8,stroke:#7a8ea6,color:#222
    classDef py fill:#e6f4e6,stroke:#4d9a4d,color:#222
    classDef data fill:#fff4d6,stroke:#c99a2e,color:#222

```

## Scenario Inputs
*scenario_inputs.py* reads, once per scenario, everything the following steps need and passes it on as one object (`ScenarioInputs`):

| | Source |
|---|---|
| `solution` | the solution of the optimization (*files/postprocessing_input/<solution>_solution.json*): buses with their trip sequences, depots and types, charging events, station decisions |
| `stop_ids` | the "stops" section of *station_id_mapping.txt*: number of a station or depot in the solution → bus stop id |
| `trips` | *trips_vbb.txt*: per trip its route, start and end stop, departure and arrival |
| `deadheads` | *deadhead_times.txt* of the preprocessing: run time between two termination points |
| `vehicle_types` | *sumo/electric/e_type.add.xml*: per *friendly_name* the vType id and battery capacity |

## Station ID Matching
*station_id_matching.py* determines the charging stations of a scenario: the two depots (defined in `DEPOTS`) followed by every station the solution invests in (*investment_period* set), minus the config's *inactive_stations*. Each station gets its bus stop's lane and positions, its coordinates (from *e_bus_stops.add.xml*) and its roof area (*pv_area_estimation.csv*). The list is used for the PV check and the stations files.

## Charging Stations
*build_charging_stations.py* writes, per seed, the stations file with the charging power and the storage and PV parameters of every station; described in [Energy Storage System](./ess_doc.md).

```mermaid
classDiagram
    class c_scenario_eBuS_postprocessing_charging_stations_ChargingStations["ChargingStations"] {
        +net
        +STATION_ROOT
        +ROUTE_ROOT
        +OUTPUT_PATH
        +AREA_LOOKUP
        +SOLUTION
        +station_id_mapping
        +POWER
        ... +4 attributes
        +__init__(net, station_root, route_root, output_path, area_path, solution_path, station_id_path, power, total_power_factor, allow_depot_charging, depot_total_power_factor, inactive_list)
        +station_id_lookup(station_id_mapping_path) dict
        +area_lookup(area_df)
        +charging_stations_from_solution()
        +main()
    }
```

## Build Vehicles
The *build_vehicles.py* script is the first step of creating the desired buses in the form utilized by SUMO, *e_vehicles.rou.xml*. The number, type and depot affiliation is determined by the solution file: one vehicle "bus_{id from solution}" per bus.
- **Type and battery:** the vType whose *friendly_name* in *e_type.add.xml* equals the bus's *bus_type_name* in the solution; the starting charge is its battery capacity × *soc_percentage*. A type name without such a vType stops the run with an error listing the known names. Data on line-type association is taken from [berliner-lininchronik.de](https://www.berliner-linienchronik.de/fahrzeuge-bvg.html) (Sawall, Fabian; 2026).
- **Departure:** 0 s, or with the config's *offset* the start of the first trip minus the deadhead from the start depot minus *offset*. The depot's bus stop comes from *station_id_mapping.txt*.
- The vehicles are sorted by departure, as SUMO requires.

```mermaid
classDiagram
    class c_scenario_eBuS_postprocessing_build_vehicles_BuildVehicles["BuildVehicles"] {
        +SOLUTION_PATH
        +VEHICLES_OUTPUT
        +SOC_PERCENTAGE
        +OFFSET
        +DEPOTS
        +dict~Any Any~ trip_to_start
        +dict~Any Any~ trip_to_end
        +dict~Any Any~ trip_to_depart
        ... +2 attributes
        +__init__(solution_path, vehicles_output, soc_percentage, tripp_dict, deadhead_path, offset)
        +main()
        +calculate_departure(bus, offset) int
        +run_sort_routes(root) None
    }
```

## Build Routes

The creation of routes in *build_routes.py* is a centerpiece of the scenario preparation, *e_routes.rou.xml*. Per bus it stitches one route "bus_{id}_route" from the solution's trip sequence:
- the edges of each trip from the preprocessed routes, joined by the deadhead routes between consecutive trips;
- the stops of each trip, shifted to the trip's departure in *trips_vbb.txt*;
- the charging events of the solution as stops at the charging station: before a trip at its first stop, or after a trip at its last stop. An event that fits neither is reported and dropped;
- the deadheads from the start depot and to the end depot, with parking stops at the depots (the end depot stop lasts until a fixed time, or arrival + *despawn_offset*);
- duplicate consecutive edges and stops are removed.

```mermaid
classDiagram
    class c_scenario_eBuS_postprocessing_build_routes_BuildRoutes["BuildRoutes"] {
        +solution_dict
        +station_id_dict
        +trips_df
        +original_routes
        +deadhead_timings
        +output_path
        +offset
        +__init__(solution_path, station_id_map_path, trips_path, routes_path, deadhead_timing_path, output_path, despawn_offset)
        +main()
        +build_deadheads(last_stop, first_stop)
        +remove_duplicate_edges(edges)
        +remove_duplicate_stops(stops)
        +build_depot_deadheads(bus, first_stop, last_stop)
        +old_build_stops(trip, original_trip_id, route_id, charging_events)
        +build_stops(trip, original_trip_id, route_id, charging_events)
        ... +4 methods
    }
```

## Build Types
*build_types.py* writes the scenario's *e_type.add.xml*: the template *sumo/electric/e_type.add.xml* with the config's *constant_power_intake* and *energy_recuperation* in every vType (see [Electric files](./electric_doc.md)).

## Extend Routes
*extend_routes.py* chains the one-day routes over all simulated days, *e<days>_routes_extended.rou.xml*: per depot and vehicle type, the bus arriving first in the evening takes over the route that leaves first the next morning (first in, first out). The depot stop of each day lasts until the departure of the next day's route. The routes are written in a fixed order, so the file is identical in every run.

## Extend Traffic
*extend_traffic.py* turns the one-day background traffic (`[traffic] source`) into the traffic of the whole simulation, *extended_traffic/e<days>_<source>_<density>pct.rou.gz*: every day replays the same 24 hours with shifted times and ids prefixed `d<day>_`, the last day up to the simulation end, and only `traffic_density` percent of the vehicles (evenly spread, the same on every day) are kept. The source is read once; the result is sorted by departure. The file is reused by every scenario with the same source, days and density, and only rebuilt with `--rebuild`.

## Heuristic Postprocessing
There is no wrapper class any more: [ebus_main](./ebus_main_doc.md) calls the steps above directly, in the order of this page. The diagram below still shows the former *HeuristicPostprocessing* class.

```mermaid
classDiagram
    class c_scenario_eBuS_postprocessing_heuristic_postprocessing_HeuristicPostprocessing["HeuristicPostprocessing"] {
        +net
        +station_root
        +route_root
        +output_path
        +area_path
        +input_path
        +input_dict
        +deadhead_path
        ... +12 attributes
        +__init__(net, station_root, route_root, output_path, area_path, input_path, input_dict, deadhead_path, soc_percentage, merged_routes, merged_routes_output, vehicles_output, station_id_path, chargingstation_power, total_power_factor, offset, despawn_offset, allow_depot_charging, depot_total_power_factor, inactive_list)
        +main()
    }
```

Next Chapter [PV estimation](./pv_estimation_doc.md).
