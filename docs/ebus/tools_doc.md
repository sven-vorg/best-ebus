# Output processing and tools

A run of [ebus_main](./ebus_main_doc.md) ends with one archive per call, *ebus_<run_id>.tar*, holding the run folders as SUMO wrote them. Everything after that happens locally, with the tools below, all run from *scenario/eBuS*.

```
scenario/eBuS/
    output_processing/
        archive_output.py     packs the run folders (called by ebus_main)
        merge_output.py       merges the seeds of each run
        create_duckdb.py      builds the analysis database
        xml2csv.py            XML outputs to CSV (SUMO's xml2csv)
    analysis/                 notebooks and text_dashboard.py
    scripts/depleted_trips.py
```

## From the archive to the database

```
tar -xf ebus_<run_id>.tar
python output_processing/merge_output.py <unpacked folder>
python output_processing/create_duckdb.py <unpacked folder> --db database/eBuS.duckdb
```

### Archive (archive_output.py)
Called by *ebus_main* once every seed of every scenario of a call is complete. All run folders go into one uncompressed tar (most outputs are parquet, compressed already), written under a temporary name, checked file by file, and only then the run folders are deleted. One large file per run is what the HPC's */scratch* prefers and is easy to transfer.

### Merge (merge_output.py)
`python output_processing/merge_output.py <folder> [--threads N]`, *folder* being the unpacked archive, an output folder with run folders, or one run folder. For every run folder (the seeds come from its *completed_seeds.txt*):

1. The XML outputs (*summary*, *tripinfo*, *statistics*) are converted to CSV with SUMO's xml2csv (needs `SUMO_HOME`).
2. All seeds of each output type are written into one *multirun_<type>.parquet* with an added `seed` column.
3. The merged file must have as many rows as its inputs; only then the per-seed files are deleted.

It is safe to repeat, e.g. after an interruption. A missing seed file stops it without deleting anything; empty outputs are reported.

### Database (create_duckdb.py)
`python output_processing/create_duckdb.py [<folder>] [--db FILE]` builds a **new** DuckDB database (an existing file is never overwritten). Default folder: the output folder; default database: *database/ebus_<timestamp>.duckdb*.

Every file of a run folder *<scenario>_run_<run_id>/* adds its rows to the table **multirun_<type>**, with the columns `scenario` and `run_id` added: `multirun_battery`, `multirun_chargingstations`, `multirun_stopinfo`, `multirun_ses`, `multirun_summary`, `multirun_tripinfo`, `multirun_statistics`. Merged files carry the `seed` column already; per-seed files of older runs (*<seed>_multirun_<type>.<csv|parquet>*, also in *<seed>_directory/*) get it from their name. Columns are matched by name, so runs of different versions can share a table.

## Analysis
The notebooks in *analysis/* (charging stations, energy consumption, vehicles, delays, state of charge) query these tables from a database in *database/*. *analysis/text_dashboard.py* writes a compact text summary of a database (infrastructure, delays, energy efficiency, total energy, storage energy); the database and output paths are set at the end of the file.

## Other tools

| Tool | Call | Purpose |
|---|---|---|
| *scripts/depleted_trips.py* | `<tripinfo.xml> <routes.rou.xml> [-o CSV]` | The trips each bus could no longer serve after its battery was depleted (*depleted* > 0 in the tripinfo output), from its route. Also usable from a notebook: `find_depleted_trips(tripinfo, routes)`. |
| *pv_estimation/pv_backfill.py* | `--missing CSV` or `--stations XML --year Y --month M` | Fetches PV data from PVGIS, see [PV estimation](./pv_estimation_doc.md#fetching-pv_backfillpy). |
| *preprocessing/optimizer_input.py* | `<config>` | Input files of the optimization, see [preprocessing](./preprocessing_doc.md#optimizer-input). |

Next Chapter [HPC](./hpc_doc.md).
