# Extension of the scenario

## Adding Depots
A new depot needs, in this order:

1. **Network:** the depot's edges and a bus stop named `bs_<name>` (created in netedit, in *berlin.net.xml* and the bus stops file), see the [SUMO docs on bus stops](https://sumo.dlr.de/docs/Simulation/Public_Transport.html#bus_stops).
2. **Charging station:** an entry in `DEPOTS` in *scenario/eBuS/postprocessing/station_id_matching.py* (id `cd_<name>_01`, lane, positions, coordinates); the depot charging control finds depot stations by the `cd_` prefix.
3. **Solution mapping:** if the optimization uses the depot, its number must map to `bs_<name>` in the "stops" section of *station_id_mapping.txt*.
4. **Config:** the lines served from the depot name it in `[heuristic_preprocessing.lines]`; the depots of a scenario are taken from there (see [Scenario configuration](./ebus_scenario_config_doc.md#depots)).

## Passenger cars (background traffic)
The passenger traffic of BeST is part of every simulation: the sumocfg lists *berlin_traffic.rou.xml*, and every job replaces it with the traffic extended to the scenario's simulated days and thinned to `[traffic] traffic_density` percent (see [postprocessing](./postprocessing_doc.md#extend-traffic)). The density is the main lever for runtime and memory.

The effects of the traffic upon the energy consumption, punctuality, route completion and PSC aptitude are very interesting. However, the scale and number of vehicles requires very capable hardware: at full density a simulation may take multiple days to compute, and depending on configuration large amounts of output data are generated. The recommendation is therefore to limit the output to necessary and aggregated files and to choose the density with care.
A previous run at full density on a system using an Intel i7 14700 silently failed at an unknown time due to limited storage space, but had exceeded 18 hours. Simulation speed may drop below real time.

Next Chapter [Main Page](./documentation_best-ebus.md).
