# Scenario/preprocessing
Scripts in *preprocessing* derive from the network and the bus routes of BeST what the simulation needs for the lines of a scenario: the bus stops with coordinates, the routes of the lines trimmed to their first and last stop, and the deadheads between all end stops and depots. They run in phase 1 of every [ebus_main](./ebus_main_doc.md) call, once per scenario; the network is loaded once and shared.
The input files of the optimization (the heuristic) are written by a separate tool, [optimizer_input.py](#optimizer-input).

The results go to the scenario's folders (default *scenario/eBuS/files/scenarios/<scenario>/* and *scenario/sumo/electric/<scenario>/*, see `EBUS_WORK_DIR`).

```mermaid
flowchart TB
    n1("scenario/"):::root
        n2("eBuS/"):::folder
        n1 --> n2
        n29("preprocessing/"):::folder
        n2 --> n29
        n30["coordinate_calculator.py"]:::py
        n29 --> n30
        n33["filter_lines.py"]:::py
        n29 --> n33
        n35["termination_points.py"]:::py
        n29 --> n35
        n31["cut_lines.py"]:::py
        n29 --> n31
        n32["deadhead_calculator.py"]:::py
        n29 --> n32
        n34["heuristic_preprocessing.py"]:::py
        n29 --> n34
        n36["optimizer_input.py"]:::py
        n29 --> n36
    classDef root fill:#d9e8ff,stroke:#3b6fb6,color:#111,font-weight:bold
    classDef folder fill:#eef3f8,stroke:#7a8ea6,color:#222
    classDef py fill:#e6f4e6,stroke:#4d9a4d,color:#222
    classDef data fill:#fff4d6,stroke:#c99a2e,color:#222
```

## Coordinate Calculator
The *coordinate_calculator* copies *sumo/berlin_bus_stops.add.xml* and adds the real-world coordinates of every bus stop as a `<param key="coordinates" value="lon,lat"/>`. The position is the middle of the stop on its lane (between *startPos* and *endPos*), converted with sumolib (**positionAtShapeOffset**, **convertXY2LonLat**). The copy, *e_bus_stops.add.xml* in the scenario's SUMO folder, is the bus stops file SUMO loads and the source of the charging stations' coordinates for the [PV estimation](./pv_estimation_doc.md). *berlin_bus_stops.add.xml* is only read here; further params of the bus stops can be added in the copy.

```mermaid
classDiagram
    class c_scenario_eBuS_preprocessing_coordinate_calculator_CoordinateCalculator["CoordinateCalculator"] {
        +net_file_path
        +bus_stops_file_path
        +net
        +bus_stops_tree
        +bus_stops_root
        +__init__(net_file_path, bus_stops_file_path)
        +add_coordinates_to_bus_stops()
        +save(output_path)
    }
```

## Filter Lines
The *filter_lines* script reads *berlin_bus.rou.xml* and keeps only the routes of the lines in the *[heuristic_preprocessing.lines]* table of the scenario config; all flows are removed, as eBuS uses persistent vehicles instead of BeST's flows. From the flows it calculates, per route, the period and the number of trips per day.
For the optimization, `write_trips` turns these into *trips_best.txt* (one row per trip with start and end stop, their names and coordinates, departure and arrival); the simulation itself does not use that file.

```mermaid
classDiagram
    class c_scenario_eBuS_preprocessing_filter_lines_FilterLines["FilterLines"] {
        +routes_tree
        +routes_root
        +selected_lines
        +lines
        +bus_stops_tree
        +bus_stops_root
        +output_dir
        +route_calculations
        +__init__(routes_file, selected_lines, bus_stops_file, output_dir)
        +extract_flow_information()
        +routes_to_trips(create_csv)
        +main()
        +parse_time(t)
        +stop_name_dict()
        +stop_coord_dict()
    }
```

## Termination Points
The *termination_points* script collects the first and last stop of every remaining route, plus the bus stop `bs_<depot>` of every depot of the lines. These are the points between which deadheads are needed. In the pipeline they stay in memory; for the optimization they are written to *termination_points.txt*.

## Cut Lines

The *cut_lines* script again is very simple and does as its name suggests. It cuts all edges before the first occurrence of the departure station and after the last occurrence of the arrival station. This is necessary as buses may perform undesired circling back operations, drive to unmarked waiting spots, or perform a simulation exiting route in the original GTFS data used by BeSt.

```mermaid
classDiagram
    class c_scenario_eBuS_preprocessing_cut_lines_CutLines["CutLines"] {
        +stations_path
        +routes_root
        +stations_root
        +__init__(stations_path, routes_root)
        +trim_routes()
        +write_to_xml(output_path)
    }
```

## Deadhead Calculator
The *deadhead_calculator* picks up where the routes were left after cutting and filtering. For every pair of termination points it calculates the fastest path in the network (sumolib **getFastestPath**) and
- appends it as a route named "{FromStopId}_{ToStopId}" to the trimmed routes, written as *e_preprocessed_routes.rou.xml*, from which all bus routes are later assembled;
- writes its run time to *deadhead_times.txt* (`FromStopID;ToStopID;RunTime`, seconds), used by the [postprocessing](./postprocessing_doc.md) and as input of the optimization.

```mermaid
classDiagram
    class c_scenario_eBuS_preprocessing_deadhead_calculator_DeadheadCalculator["DeadheadCalculator"] {
        +net
        +routes_root
        +station_root
        +termination_points
        +depots
        +output
        +__init__(network, stations, routes_root, termination_points, depots, output)
        +calculate_station_deadheads()
    }
```

## Heuristic Preprocessing
*heuristic_preprocessing.py* runs the scripts above in order: coordinates, filter, termination points, cut, deadheads. It gets the loaded network from its caller. The depots are those named in the config's *lines* (`line_depots`); there is no separate list.

```mermaid
classDiagram
    direction TB
    class c_scenario_eBuS_preprocessing_heuristic_preprocessing_HeuristicPreprocessing["HeuristicPreprocessing"] {
        +routes_file
        +stations_file
        +network_file
        +selected_lines
        +termination_points
        +depots
        +output_dir
        +__init__(routes_file, stations_file, network_file, selected_lines, termination_points, depots, output_dir)
        +main()
    }
```

## Optimizer Input
*optimizer_input.py* writes the input files of the optimization for the lines of a scenario config, into *files/scenarios/<scenario>/*: *trips_best.txt*, *termination_points.txt* and *deadhead_times.txt* (plus the preprocessing files above). It is not part of the simulation pipeline.

```
python preprocessing/optimizer_input.py summer
```

Next Chapter [Scenario/postprocessing](./postprocessing_doc.md).
