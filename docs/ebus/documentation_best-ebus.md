# BeST-eBuS

## Introduction
The **electric Bus utilization Scenario (eBuS)** is a fork of the **[Berlin Sumo Traffic (BeST) Scenario.](https://github.com/mosaic-addons/best-scenario)**
It is being developed as part of a masters-thesis at the FU-Berlin in 2026 with the goal of extending the capabilitys of **BeST** to simulate electric buses and their charging stations to generate data on charging behaviour and energy requierments.
Charging stations can be extended into integrated energy hubs with stationary energy storage and photovoltaic power generation, simulated within SUMO.

The simulation is intended to be able to handle multiple depots, service lines, charging stations and bus models.

To limit the scope during the development and the proof-of-concept phase, the implementation focuses on two depots, each designed for 200+ buses, servicing nearly 50 lines and implementing 94 charging Stations.

Dependencys:
* [Eclipse Sumo (Version 1.27.0)](https://github.com/eclipse-sumo/sumo/tree/main/docs), the project's own build with stationary energy storage and PV sources (*SUMO_HOME* must point to it)
* Python ≥ 3.14 with the packages of *pyproject.toml* (DuckDB, lxml, pandas, pyproj, requests, sumolib)
* An electric Vehicle Scheduling Problem (eVSP) solving methode for a baseline solution
* Online connectivity for [PVGIS-API](https://joint-research-centre.ec.europa.eu/photovoltaic-geographical-information-system-pvgis_en) calls, only to fetch PV data (locally); the simulation itself runs offline

## Quick start
From *scenario/eBuS*, with *SUMO_HOME* set:

```
python ebus_main.py sbase --workers 2     # a scenario without PV
python ebus_main.py summer --pv-only      # check the PV data of a scenario with PV
```

All options: [ebus_main](./ebus_main_doc.md).

## Chapters
1. [ebus_main](./ebus_main_doc.md): running the pipeline, flags, output
2. [Scenario configuration](./ebus_scenario_config_doc.md): every key of a scenario config
3. [Preprocessing](./preprocessing_doc.md): routes, deadheads, bus stop coordinates
4. [Postprocessing](./postprocessing_doc.md): vehicles, routes, stations, traffic from the solution
5. [PV estimation](./pv_estimation_doc.md): PV database, PV days, fetching
6. [Energy Storage System](./ess_doc.md): storage and PV at the charging stations
7. [Electric files](./electric_doc.md): vehicle types, bus stops, the sumocfg
8. [Simulation](./simulation_doc.md): jobs, parallel runs, depot charging
9. [Output processing and tools](./tools_doc.md): archive, merge, database, analysis
10. [HPC](./hpc_doc.md): running on a Slurm cluster
11. [Extension of the scenario](./extended_ebus_doc.md): depots, background traffic

## Codebase
The code base is seperated accoarding to function and progression of simulation preperation.
The structure of the repository has been left largely unchanged as it was provided by BeST.
Therefore by default there are two directorys immediatly visible, which are the docs and scenario directory.

### Docs
Within the docs reside a directory for files inheritet from BeST and a directory for eBus, where this documentation file can be found.
Furthermore within the *docs/ebus/schemata* subdirectory related drawio and mermaid diagramms are located.

### Scenario
The scenario directory holds [(almost)](#additional-files) all the requiered files for configuring and performing the simulation. Many of the contents are again inherited from BeST and will not be discussed in this document.
The two most relevant directorys therefore are eBuS and sumo, whose purpose and function will be discussed in the following. For visual overview refer to the [Diagramm](#diagramm-of-python-files) below.

#### Scenario/eBuS
The majority of content belonging to eBuS lies within the subdirectory *scenario/eBuS*.
It is here that a scenario is configured: a scenario configuration is a *.toml* file in *scenario/eBuS/configs/*, named after the scenario (*configs/summer.toml* is the scenario `summer`). Scenarios may differ in a number of ways. The structure of the configuration file mostly follows the underlying structure of the programm; the options are explained in the [scenario configuration](./ebus_scenario_config_doc.md).

Furthermore the unified entry point *ebus_main.py*, which uses configuration files for running the simulation, is within this directory.
It takes one or more scenarios on the command line and runs all seeds of all of them in parallel, see [ebus_main](./ebus_main_doc.md).

#### Scenario/sumo
The network, bus stops and routes of BeST, the eBuS SUMO configuration *e_berlin-bus_days.sumocfg*, and in *electric/* the vehicle types and the generated SUMO input of every scenario, see [Electric files](./electric_doc.md). Simulation output goes to *scenario/sumo/output* unless `EBUS_OUTPUT_DIR` is set.

<a id="diagramm-of-python-files"></a>The follwing diagramm shows a highlevel view of the execution process.
```mermaid
flowchart TB
    n31(("Start")) --> n11("Python Module Heuristic Preprocessing")
    n25[/"BeST Network Infrastructure Flows"/] --> n11 & n16("Sumolib Deadhead Timings between Termination Points")
    n11 --> n26[/"BeST Route Components preprocessed routes"/]
    n16 --> n6("Cross-Line charging solution and station decisions (Janus R., n.y.)")
    n43[/"VBB GTFS Scheduling Data"/] -.-> n6
    n6 --> n13("Python Module Heuristic Postprocessing")
    n26 --> n13
    n44("PV Area at Stations") --> n4("API-Call PVGIS v6 (Falangas, et al., 2026)")
    n4 --> n45[/"PV Database"/]
    n45 --> n13
    n29[/"Vehicle and Depot Information (Sawall F., n.y.)"/] -.-> n41[/"Manufacturer Data & Press Statements"/] & n13
    n41 -.-> n39[/"Scenario Data e_types"/]
    n13 --> n23[/"Scenario Data e_routes e_vehicles e_stations with storage and PV"/]
    subgraph SUMO
      n35("eBuS Simulation incl. energy storage and PV")
    end
    n23 --> n35
    n39 --> n35
    n35 --> n21[/"Output Files battery chargingstations ses stopinfo tripinfo summary statistics"/]
    n21 --> n46("Archive, merge, DuckDB database")
    n46 --> n20("Dashboard & Plotting of Output Data")
    n20 --> n32(("Termination"))
```



### Additional Files



#### Notes and Extras

* The directory *scenario/eBuS* should be refactored to *scenario/ebus* for ease of use, Linux <-> Windows compatibilty and simply for convention.
