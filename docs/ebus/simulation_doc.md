# Scenario/eBuS/simulation

*simulation/* runs the SUMO simulations of a call of [ebus_main](./ebus_main_doc.md) (phase 4): one simulation, a *job*, per seed of every scenario.

```
scenario/eBuS/simulation/
    run_simulation.py           jobs, command lines, the process pool
    depot_charging_control.py   blocking the depot charging until all buses have left
```

## A job
A job carries everything its simulation needs, so jobs of different scenarios run side by side and the base sumocfg is never edited:

| | |
|---|---|
| scenario, seed | the job's name in the log, e.g. `summer seed 70` |
| sumocfg | the base configuration (*e_berlin-bus_days.sumocfg*) |
| file overrides | the sumocfg entries replaced by the scenario's and seed's files (see [Electric files](./electric_doc.md#the-sumo-configuration-e_berlin-bus_dayssumocfg)) |
| end | `days` × 86,400 s + 7,200 s |
| output prefix | *<run folder>/<seed>_multirun_*, put in front of every output file name |
| block depot charging | `block_depot_charging_until_departure` of the config |

The command line is `sumo -c <sumocfg> --seed <seed> --end <end> --output-prefix <prefix> --route-files ... --additional-files ...`, where the route and additional file lists are those of the sumocfg with the replaced entries. An override whose file name is not in the sumocfg is an error, as it would silently do nothing. `--dry-run` prints these command lines.

## Running the jobs
`run_jobs` runs all jobs in a process pool with `--workers` processes (default: the CPUs available). Each job gets a fresh process, as libsumo allows only one simulation per process. In its process a job

1. starts SUMO through libsumo (TraCI if libsumo is not available) in the folder of the sumocfg,
2. blocks the depot charging if configured (below),
3. runs the rest of the simulation to its end without further interaction, and closes it.

A failing job is logged and the others finish. After every job that finished without error, the main process appends its seed to *completed_seeds.txt* in the scenario's run folder, which is what `--resume` skips. Worker processes log in the same format as the main process.

## Blocking the depot charging
With `block_depot_charging_until_departure = true` the buses leave their depots without charging there first:

1. At the start, the charging power of every depot charging station (id `cd_...`) is set to 0.
2. The simulation runs step by step until every bus has left: it has departed and its stop at the depot has ended, or it is no longer in the network.
3. The original charging power is restored, so the buses can charge when they return after operations.

The log reports, per seed, when the charging was restored; buses that never counted as left are reported as a warning. Without blocking, the simulation runs without any interaction.

Next Chapter [Output processing and tools](./tools_doc.md).
