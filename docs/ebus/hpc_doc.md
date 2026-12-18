# Running on the HPC (Slurm)

The pipeline runs unchanged on a Slurm cluster (developed for the FU Berlin HPC): Python coordinates everything, Slurm only provides the CPUs and memory. Three things differ from a local run:

- **No internet.** The PV data is fetched locally and the database copied to the cluster ([PV estimation](./pv_estimation_doc.md)); the pipeline only reads it.
- **Container.** SUMO (the project's build) and Python come from an Apptainer image; every call runs inside it.
- **Storage.** Large output and the generated files go to the scratch file system (`EBUS_OUTPUT_DIR`, `EBUS_WORK_DIR`); each call ends with one archive instead of many small files.

## Job scripts
The job scripts live in *slurm/* at the top of the repository. They contain cluster- and user-specific paths and are therefore not in git; copy the folder to the cluster by hand. *slurm/README.md* describes them in detail.

| Script | Resources | Does |
|---|---|---|
| *slurm/env.sh* | | Paths (repository, container image, scratch folders), one thread per simulation process, the `container` helper. Sourced by both job scripts. |
| *slurm/prepare.sh* `<scenarios>` | 1 CPU, 16 GB, 4 h | Checks the container (Python version, packages, `SUMO_HOME`), then `ebus_main.py <scenarios> --dry-run`: PV check and all generated files, including the extended traffic, without simulating. Prints one SUMO command per simulation. |
| *slurm/run_ebus.sh* `<scenarios> [--resume RUN_ID]` | 16 CPUs × 6 GB, 24 h | `ebus_main.py <scenarios> --workers ${SLURM_CPUS_PER_TASK}`. Arguments after the script name are passed on. |

One simulation uses one CPU and about 5 GB of memory, so the CPUs of the run job should equal the number of simulations (seeds of all scenarios together, at most one node). Other values without editing the script: `sbatch --cpus-per-task=5 slurm/run_ebus.sh summer`. Slurm's default memory per CPU is tiny, so `--mem-per-cpu` must always be set.

## A run

1. Locally: fill the PV database (`ebus_main.py <scenarios> --pv-only`, `pv_backfill.py --missing ...`) and copy it to the cluster.
2. `sbatch slurm/prepare.sh <scenarios>`, read its log. Exit code 3 means PV data is missing.
3. `sbatch slurm/run_ebus.sh <scenarios>`.
4. Watch with `squeue --me`, the log in the log folder of the scripts; stop with `scancel <jobid>`. After the end, `sacct -j <jobid> --format=JobID,Elapsed,MaxRSS,State` shows runtime and peak memory (of all simulations together).
5. Copy *ebus_<run_id>.tar* from the scratch output folder to the local machine (scratch has no backup) and process it there ([Output processing and tools](./tools_doc.md)).

The run ID is `<timestamp>_<SLURM_JOB_ID>`, so run folder, archive and Slurm log carry the same job number.

## Time limit and resume
A job stopped by its time limit keeps every finished seed. The run ID is the first line of the log; `sbatch slurm/run_ebus.sh <same scenarios> --resume <run_id>` simulates only the missing seeds and then writes the archive.

Next Chapter [Extension of the scenario](./extended_ebus_doc.md).
