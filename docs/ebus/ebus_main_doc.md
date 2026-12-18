# Scenario/ebus main

*scenario/eBuS/ebus_main.py* is the entry point of the pipeline. For one or more [scenario configs](./ebus_scenario_config_doc.md) it builds every input file SUMO needs, checks the PV data, runs one SUMO simulation per seed of every scenario in parallel and, once all seeds are done, packs the results into one archive.

The same command runs locally and on the HPC (Slurm); only the resources and, via environment variables, the folders differ.

## Usage

Run from *scenario/eBuS* (or give the path to *ebus_main.py*):

```
python ebus_main.py <config> [<config> ...] [--workers N] [--dry-run] [--pv-only] [--resume RUN_ID] [--rebuild]
```

Examples:

```
python ebus_main.py sbase                          # one scenario, as many parallel simulations as CPUs
python ebus_main.py sbase increased reduced --workers 4
python ebus_main.py summer winter --pv-only        # only check whether the PV data is complete
python ebus_main.py summer --dry-run               # build everything, print the SUMO commands, simulate nothing
python ebus_main.py sbase increased reduced --resume 20261218_093000_123456
```

`python ebus_main.py --help` lists the same options.

## Arguments and flags

| Argument | Default | Effect |
|---|---|---|
| `configs` (one or more) | required | The scenarios to run. Each one is a path to a *.toml* file, a file name in *configs/* or a scenario name (`summer` → *configs/summer.toml*). The scenario's name is the file name without *.toml* (an old prefix *ebus_config_* is dropped). The same scenario twice is an error. |
| `--workers N` | the CPUs available to the process (`os.process_cpu_count()`) | Number of simulations running at the same time. Every seed of every scenario is one simulation on one CPU, so `3` scenarios with `5` seeds each are 15 simulations. With fewer workers the rest wait for a free one. Each simulation needs about 5 GB of memory: on a laptop set this explicitly. In a Slurm script: `--workers ${SLURM_CPUS_PER_TASK}`. |
| `--dry-run` | off | Runs everything up to the simulation (phases 1–3, including the traffic extension), then prints the number of jobs and the SUMO command of each, and stops. Nothing is simulated, no run folder is created. Missing PV data stops it with exit code 3, as in a normal run. Useful to prepare the files in a small job and to see how many CPUs a run needs. |
| `--pv-only` | off | Stops after the PV check (phase 2). Prints "PV data complete" or ends with exit code 3 and a list of the missing PV data (see [PV data](#filling-the-pv-data-locally)). Writes only the preprocessing files of phase 1. Takes precedence over `--dry-run`. |
| `--resume RUN_ID` | off | Continues an interrupted run in its existing run folders: only the seeds not yet listed in their *completed_seeds.txt* are simulated, then the archive is written. `RUN_ID` is the end of the run folder name (`summer_run_20261218_093000_123456` → `20261218_093000_123456`); it is also the first line of the log. Give the same scenarios as in the original call. If the run is already archived, nothing happens. Phases 1–3 run again (fast, except for a missing traffic file). |
| `--rebuild` | off | Builds the extended traffic again even if the file exists. It is the only file reused between runs; all other generated files are rebuilt on every call. Needed only if the traffic source changed. |
| `-h`, `--help` | | Shows the options and exits. |

The number of simulations, the days, seeds, PV month and all model values come from the configs, not from flags.

## Environment variables

| Variable | Required | Effect |
|---|---|---|
| `SUMO_HOME` | yes | The SUMO build to use (with the stationary energy storage): *$SUMO_HOME/bin/sumo* and the Python tools (*libsumo*, *sumolib*) in *$SUMO_HOME/tools*. |
| `EBUS_OUTPUT_DIR` | no | Folder of the run folders, archives and PV lists. Default: *scenario/sumo/output*. On the HPC: a folder on */scratch*. |
| `EBUS_WORK_DIR` | no | Folder of the generated files (preprocessing, SUMO input per scenario, extended traffic). Default: *scenario/eBuS/files/scenarios* and *scenario/sumo/electric*; with the variable: *<dir>/scenarios* and *<dir>/electric*. |
| `EBUS_PV_DB` | no | The PV database. Default: *scenario/eBuS/pv_estimation/data/pv_ebus.duckdb*. The pipeline only reads it. |
| `SLURM_JOB_ID` | set by Slurm | Appended to the run ID, so run folder and Slurm log carry the same number. |

Relative paths in the `EBUS_*` variables are made absolute.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Finished: all seeds simulated (and archived), or `--dry-run` / `--pv-only` completed, or the resumed run was already archived. |
| 1 | At least one seed failed (the log lists them and prints the `--resume` command), or an error stopped the run (e.g. a missing input file, an unknown run ID for `--resume`; the traceback is in the log). |
| 2 | Wrong call: an unknown flag or no config (from the argument parser). |
| 3 | PV data missing for selected (date, station) pairs. The list is in *<EBUS_OUTPUT_DIR>/pv_missing_<run_id>.csv*. |

## What a run does

**Phase 0 — load.** Every config is read and checked (solution file, traffic source). The run ID (`YYYYMMDD_HHMMSS`, plus `_<SLURM_JOB_ID>` in a Slurm job) is written to the log first. Nothing is written yet.

**Phase 1 — preprocessing and stations, per scenario.** The network is loaded once.
- *e_bus_stops.add.xml*: a copy of *berlin_bus_stops.add.xml* with the coordinates of every stop (middle of the stop). SUMO loads this copy.
- The routes of the lines in the config, trimmed to their first and last stop, and the deadheads (fastest paths) between all end stops and depots: *deadhead_times.txt*, *e_preprocessed_routes.rou.xml*. The depots are those named in the config's *lines*.
- The solution, the station ids, the timetable trips and the deadheads are read once (*ScenarioInputs*).
- The charging stations: the depots plus the stations chosen in the solution, minus *inactive_stations*, with coordinates and roof area.

**Phase 2 — PV check.** For every scenario with `pv_factor > 0` each seed gets its PV dates (always the same for a seed, see [PV estimation](./pv_estimation_doc.md)); every (date, station) pair is checked in the PV database. Missing data ends the run with exit code 3. Scenarios with `pv_factor = 0` need no PV data.

**Phase 3 — simulation files.**
- *e_vehicles.rou.xml*: one vehicle per bus of the solution; vType and battery capacity from *e_type.add.xml* (its *friendly_name* is the solution's *bus_type_name*), starting charge = capacity × *soc_percentage*.
- *e_routes.rou.xml*: per bus depot → trips with deadheads and charging stops → depot.
- *e_type.add.xml*: the template with the config's auxiliary power and recuperation.
- *e<days>_routes_extended.rou.xml*: the routes chained over all simulated days.
- The extended traffic *e<days>_<source>_<density>pct.rou.gz* (reused, see `--rebuild`).
- One stations file per seed with storage and the PV values of its dates.

**Phase 4 — simulation.** One job per (scenario, seed); the base sumocfg is never edited, each job replaces its bus stops, routes, vehicles, types, stations and traffic files on the command line and sets seed, end (days × 86400 s + 2 h) and output folder. Jobs run in a process pool (`--workers`); a finished seed is recorded in *completed_seeds.txt* at once. Optionally the depot charging is blocked until all buses have left (*block_depot_charging_until_departure*).

**Phase 5 — archive.** Once every seed of every scenario is complete, all run folders go into one archive *ebus_<run_id>.tar*; it is checked, then the folders are deleted.

## Output

In `EBUS_OUTPUT_DIR`:

```
<scenario>_run_<run_id>/                 one per scenario of the call, until archived
    <seed>_multirun_battery.parquet
    <seed>_multirun_chargingstations.parquet
    <seed>_multirun_stopinfo.parquet
    <seed>_multirun_ses.parquet          stationary energy storage
    <seed>_multirun_summary.xml
    <seed>_multirun_tripinfo.xml
    <seed>_multirun_statistics.xml
    completed_seeds.txt                  finished seeds (for --resume)
    pv_dates.csv                         seed, day, PV date (scenarios with PV)
ebus_<run_id>.tar                        all run folders of the call, once complete
pv_missing_<run_id>.csv                  only if PV data is missing
```

The analysis works on a DuckDB database built locally from the archive (see [Related tools](#related-tools)).

## Typical workflows

**Test run (no PV data needed):** `python ebus_main.py sbase --workers 2` — *sbase* and *wbase* have `pv_factor = 0`.

<a id="filling-the-pv-data-locally"></a>**Filling the PV data locally** (needs internet; never on the HPC). Repeat until the check passes, then copy the database to where the runs read it:

```
python ebus_main.py summer winter --pv-only
python pv_estimation/pv_backfill.py --missing ../sumo/output/pv_missing_<run_id>.csv
```

A day PVGIS returns incomplete is banned; the seeds that had it get a replacement date, which the next check may report as missing.

**Interrupted run:** the run ID is in the first log line; `python ebus_main.py <same scenarios> --resume <run_id>`.

**HPC:** the job scripts in *slurm/* (kept out of git, see *slurm/README.md*) set the `EBUS_*` folders on */scratch* and call `ebus_main.py` with `--dry-run` (preparation job) and `--workers ${SLURM_CPUS_PER_TASK}` (run job) inside the SUMO container.

## Related tools

All run from *scenario/eBuS*.

| Tool | Call | Purpose |
|---|---|---|
| *pv_estimation/pv_backfill.py* | `--missing CSV` or `--stations XML --year Y --month M`; optional `--db FILE`, `--max-requests N` | The only way PV data is fetched from PVGIS (100 requests per hour). `--missing` fetches exactly the pairs of a *pv_missing_*.csv*, `--stations` a whole month for the stations of a stations file. |
| *preprocessing/optimizer_input.py* | `<config>` | Input files of the optimization (*trips_best.txt*, *termination_points.txt*, *deadhead_times.txt*) for the lines of a config, in *files/scenarios/<scenario>/*. Not part of the simulation. |
| *output_processing/merge_output.py* | `<folder>` [`--threads N`] | After `tar -xf ebus_<run_id>.tar`: converts the XML outputs and merges the seeds of each run into one *multirun_<type>.parquet* per output type (with a *seed* column); the per-seed files are deleted after a row check. |
| *output_processing/create_duckdb.py* | [`<folder>`] [`--db FILE`] | Builds a new DuckDB database with one table *multirun_<type>* (columns *scenario*, *run_id*, *seed* added) from merged or per-seed outputs, e.g. `--db database/eBuS.duckdb` for the analysis notebooks. Refuses to overwrite an existing database. |
| *scripts/depleted_trips.py* | `<tripinfo.xml> <routes.rou.xml>` [`-o CSV`] | The trips each bus could no longer serve after its battery was depleted (*depleted* > 0 in the tripinfo output), from its route; also usable from a notebook (`find_depleted_trips`). |

Next Chapter [Scenario configuration](./ebus_scenario_config_doc.md).
