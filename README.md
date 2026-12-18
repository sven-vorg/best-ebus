# ReadMe for the eBuS extension to the BeST-Scenario

The **electric Bus utilization Scenario (eBuS)** is a fork of the **[Berlin Sumo Traffic (BeST) Scenario.](https://github.com/mosaic-addons/best-scenario)**
It is being developed as part of a masters-thesis at the FU-Berlin in 2026 with the goal of extending the capabilitys of **BeST** to simulate electric buses and their charging stations to generate data on charging behaviour and energy requierments.
Charging stations can be extended into integrated energy hubs with stationary energy storage and photovoltaic power generation, simulated within SUMO.

The simulation is intended to be able to handle multiple depots, service lines, charging stations and bus models.

To limit the scope during the development and the proof-of-concept phase, the implementation focuses on two depots, each designed for 200+ buses, servicing nearly 50 lines and implementing 94 charging Stations.

This ReadMe is currently being updated.

Dependencys:
* [Eclipse Sumo (Version 1.27.0)](https://github.com/eclipse-sumo/sumo/tree/main/docs), the project's own build with stationary energy storage and PV sources (*SUMO_HOME* must point to it)
* Python ≥ 3.14 with the packages of *pyproject.toml*
* An electric Vehicle Scheduling Problem (eVSP) solving methode for a baseline solution
* Online connectivity for [PVGIS-API](https://joint-research-centre.ec.europa.eu/photovoltaic-geographical-information-system-pvgis_en) calls, only to fetch PV data (locally); the simulation itself runs offline

## Instructions
The **eBuS** directory contains most of the files and skripts needed to prepare and start a complete run of the **BeST-eBuS(cenario)**. A scenario is a config file in *scenario/eBuS/configs/*; *ebus_main.py* runs one or more of them, all seeds in parallel. From *scenario/eBuS*:

```
python ebus_main.py sbase --workers 2     # a scenario without PV
python ebus_main.py summer --pv-only      # check the PV data of a scenario with PV
```

The documentation is in *./docs/ebus/*, starting with [documentation_best-ebus.md](./docs/ebus/documentation_best-ebus.md); all options of the pipeline are in [ebus_main_doc.md](./docs/ebus/ebus_main_doc.md), running on a Slurm cluster in [hpc_doc.md](./docs/ebus/hpc_doc.md).

### Structure of the Repository
```
best-ebus/
    docs/ebus/                       documentation
    slurm/                           HPC job scripts (not in git, see docs/ebus/hpc_doc.md)
    scenario/
        eBuS/
            ebus_main.py             entry point of the pipeline
            paths.py                 all file locations
            configs/                 one .toml per scenario
            preprocessing/           routes, deadheads, bus stop coordinates; optimizer_input.py
            postprocessing/          vehicles, routes, stations, types, traffic from the solution
            pv_estimation/           PV database (data/pv_ebus.duckdb), PV days, pv_backfill.py
            simulation/              running the SUMO jobs, depot charging control
            output_processing/       archive, merge_output.py, create_duckdb.py
            analysis/                notebooks and text dashboard
            scripts/                 smaller tools
            files/
                postprocessing_input/  solution, station ids, timetable trips, roof areas
                preprocessing_input/   inputs of the optimization
                scenarios/             generated per scenario (not in git)
            database/                analysis databases (not in git)
        sumo/
            e_berlin-bus_days.sumocfg   SUMO configuration of eBuS
            electric/                vehicle types, bus stops; generated SUMO input per scenario (not in git)
            output/                  simulation output (not in git)
```

#### Heuristic Preprocessing

Skripts in *preprocessing* derive from the network and the bus routes of BeST what the simulation needs for the lines of a scenario.
Available lines are taken from *berlin_bus.rou.xml*, where there is a *to* and *from* for each.
For eBuS the type and line data has been taken from the website [berliner-lininchronik.de](https://www.berliner-linienchronik.de/fahrzeuge-bvg.html) (Sawall, Fabian; 2026) \
While manual definition of routes is possible, and adjustments can be made to fine-tune simulation behaviour, the assignment of vehciles to services is computed by a heuristic solving method (Janus, Robert; n.y.)

1. *heuristic_preprocessing.py* is a wrapper for the other skripts in the *preprocessing* directory, performing the functions calls in order.
2. *coordinate_calculator.py* adds the geographic coordinates (middle of the stop) to a copy of the bus stops, *e_bus_stops.add.xml*, which SUMO loads.
3. *filter_lines.py* removes every route and flow not belonging to the *[heuristic_preprocessing.lines]* of the scenario config from *berlin_bus.rou.xml*.
    While **BeST** operates on the **SUMO** flow-functionality, which generates and destroys vehicles for a given route periodically, **eBuS** requieres the use of persistent vehicles. The trips of each line are calculated from its routes and flows.
4. As there was an issue, with routes continuing beyond their last passenger stations, presumably to travel to operational stations, *cut_lines.py* removes these sections of routes. While it would be more accurate to also model operation stations as charging-points, this simplification was made for time expenditure reasons.
5. The calculation of deadheads, e.g. trips without passengers between service stations, is requiered to build the complete tour of a single vehicle. The skript produces the travel time between all end stops and depots, and a reference *.rou.xml* from which all later routes are constructed.

The input files of the solver (trips, termination points, deadhead times) are written by *preprocessing/optimizer_input.py*.

#### Heuristic Postprocessing

1. Assumes a solver output with a specific format: one solution file (*files/postprocessing_input/<name>_solution.json*, chosen in the config) with all vehicles and the trips they perform, the designated charging stations and charging times, and the depots.
2. The designated charging stations are read from the solution and built at the position of their bus stops; chargers at the depots are added. Charging power, stationary storage and PV are set per station from the config; there is one stations file per seed, as the PV days differ by seed.
3. The building of the final routes concatenates the building blocks from the reference route file accoarding to the solution. To handle differing departure times, vehicles and routes are split into *e_vehicles.rou.xml* and *e_routes.rou.xml*. This way timing values in the later are automatically relative to the departure time of the vehicles. For multi-day simulations the routes are chained over all days.

#### External Calls
1. PV data comes from the PVGIS v6 API. It is fetched locally with *pv_estimation/pv_backfill.py* into a DuckDB database, which the pipeline only reads.

## eBuS Directory Structure

### SUMO & electric Files

#### Depots and Vehicle Types

The depots are part of the network (edges and a bus stop `bs_<name>` each) and get their charging stations from *station_id_matching.py*. The vehicle types are defined in *sumo/electric/e_type.add.xml*; currently three bus types are defined, each matched to the solution by its *friendly_name*.

##### Limitations
Due to long vehicles blocking the comparatively short bus stops for long durations, bus length has been set to one meter.
This is a workaround for not modeling the real service stations at multiple locations. If that is done, the *cut_lines* skript will be obsolete, and the route generation will need to be adjusted.
**eBuS** currently does not provide the heuristic solver that has been used.
Users are requiered to either use the solutions provided within the repository, use their own solver, or adjust the given solution as needed.


#### Sumo Config File

**eBuS** comes with its own **SUMO** configuration file, *e_berlin-bus_days.sumocfg*. It lists the *e_* files and the background traffic and sets the outputs (battery, charging stations, stops, stationary energy storage, trips, summary, statistics). It is never edited: every simulation replaces these files on the command line with those of its scenario and seed.

## SUMO Directory Structure


## ToDos
* Only run preprocessing once per main call.
* Analysis Notebooks and Directory will be removed from Repository in a future update.
* Need to switch away from mermaid diagramms again.

## Modifications to files provided by BeST
Minor adjustments have been made to *berlin.net.xml*, to include two bus depots, one at **Cicerostraße** in Charlottenburg-Wilmersdorf, and the other at **Müllerstraße**, Wedding. Within the code these are named cicerostrasse and muellerstrasse respectively.
Additionaly whenever changes to intersections or lanes where made, these had to be mirrored by adapting the *berlin_bus.rou.xml* accordingly.

## Information & Contact
**Author:** Sven Vorgheim \
**License:** \
**Maintainer:** Sven Vorgheim \
**Email:** sven.vorgheim@fu-berlin.de \
**Project status:** Prototype v1.0\
**Last updated:** 18.12.2026

### Disclaimer
Generative AI was used in the creation process for some skripts.
