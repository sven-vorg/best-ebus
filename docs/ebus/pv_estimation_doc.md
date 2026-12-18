# Scenario/eBuS/pv_estimation

The PV yield of every charging station comes from the [PVGIS v6 API](https://joint-research-centre.ec.europa.eu/pvgis-photovoltaic-geographical-information-system_en): hourly values for a real day of the past, at the station's coordinates, for the PV installation its roof area allows. The values are fetched once and kept in a DuckDB database; the pipeline only reads that database, so it also runs without internet (e.g. on the HPC).

```
scenario/eBuS/pv_estimation/
    pv_database.py        the database, the peak power rule
    pv_date_selector.py   the PV days of each seed
    pvgis_api_call.py     one PVGIS request
    pv_backfill.py        fetching missing data (command line tool)
    data/pv_ebus.duckdb   the PV database
```

The location of the database can be changed with the environment variable `EBUS_PV_DB`.

## Peak power
*pv_database.py*. A station's installation is estimated from its free roof area (*files/postprocessing_input/pv_area_estimation.csv*): panels of 500 W on 2.4 m², whole panels only.

- `panels = floor(int(area) / 2.4)`
- `kWp = floor(panels × 500 / 1000)`

A station needs PV data only if it has an area of at least one kWp and coordinates (`needs_pv_data`); this one rule is used for fetching, for the check and for the stations files. Smaller stations get no PV.

## The database
*data/pv_ebus.duckdb*, tables:

| Table | Content |
|---|---|
| `pv_power` | One row per station and hour: `station_id`, `date`, `ts` (hour, Europe/Berlin), `hour_offset_s` ((i+1) × 3600), `peak_power` (kWp), `power_raw` (as returned by PVGIS, per kWp), `power_scaled` (`power_raw` × `peak_power`, used as Wh per hour) |
| `pv_raw_response` | The complete PVGIS answer per station and date (JSON) |
| `pv_area_estimation` | The area (m²) each station's data was fetched with |
| `banned_days` | Days for which PVGIS returned incomplete data; they are never selected |

Stored data is never changed or overwritten: a (station, date) pair is fetched once. Everything that only reads opens the database read-only, so several runs can read it at the same time; a writing process (the backfill) locks it.

## PV days of a seed
*pv_date_selector.py*. A scenario simulates `days` days of the configured `month`. Each seed gets one historical day per simulated day:

1. All days of the month in the years 2014–2025 are shuffled with the seed (always the same order for the same seed, independent of what the database contains).
2. The first `days` of that order are the seed's dates, day *i* of the simulation uses date *i*.
3. A banned day is replaced, in its own position, by the next day of the order that is neither banned nor selected. A newly banned day therefore only changes that one date of the seeds that had it.

The dates of every seed are written to *pv_dates.csv* in the run folder.

## The check in the pipeline
In phase 2 of [ebus_main](./ebus_main_doc.md), for every scenario with `pv_factor > 0`, every (date, station) pair of every seed is looked up in the database. If any is missing, the run stops with exit code 3 and writes *pv_missing_<run_id>.csv* to the output folder, one row per missing pair with everything a request needs:

```
date, station_id, coordinates, area, peak_power_kwp, scenarios
```

`python ebus_main.py <scenarios> --pv-only` runs only up to this check. Scenarios with `pv_factor = 0` need no PV data and do not open the database.

## Fetching: pv_backfill.py
The only way PV data is fetched (needs internet; never on the HPC). Run from *scenario/eBuS*:

```
python pv_estimation/pv_backfill.py --missing <pv_missing_<run_id>.csv>
python pv_estimation/pv_backfill.py --stations <stations.xml> --year 2023 --month 7
```

| Option | Effect |
|---|---|
| `--missing CSV` | Fetches exactly the pairs of a list written by the check. |
| `--stations XML --year Y --month M` | Fetches every day of a month (before today) for the `chargingStation` elements of a stations file (their `area` and `coordinates`). |
| `--db FILE` | Another database (default: the pipeline's). |
| `--max-requests N` | Stops after N requests, e.g. for an hourly scheduled job. |

Behaviour:

- At most 100 requests per hour (sliding window); the tool waits when the limit is reached.
- Pairs already stored are skipped; it is safe to run again.
- Days are processed one after another, each completed for all its stations first.
- A day with incomplete PVGIS data (missing hours) is banned, the remaining stations of that day are skipped.
- After 5 failed requests in a row it stops.
- The areas of the stations are stored in `pv_area_estimation`.

A banned day gives the seeds that had it a replacement date, which may need fetching too. So the local routine is: check, fetch, repeat until the check passes, then copy the database to where the runs read it:

```
python ebus_main.py summer winter --pv-only
python pv_estimation/pv_backfill.py --missing ../sumo/output/pv_missing_<run_id>.csv
```

## The PVGIS request
*pvgis_api_call.py*, `PVGISApiCall(db_file, date).request_pv(station, peak_power)`: one `GET` request (timeout 60 s) to `api/v6/power/broadband`:

| Parameter | Value |
|---|---|
| `latitude`, `longitude` | station coordinates |
| `installation_height` | `5` (modules above the bus roof) |
| `start_time`, `end_time` | the date, 00:00:00 to 23:59:59 |
| `surface_position_optimisation_mode` | `Orientation & Tilt` |
| `frequency` | `Hourly` |
| `timezone` | `Europe/Berlin` |
| `peak_power` | the station's kWp |

The answer must contain 24 hourly values; if any of them is empty the day is banned.

## Coordinates
The coordinates of a bus stop are computed at the middle of the stop (between *startPos* and *endPos* on its lane) by the [preprocessing](./preprocessing_doc.md). Data fetched before 2026-12-18 used the start of the lane instead (median 50 m, at most about 600 m away); a spot check of the most shifted stations showed less than 0.2 % difference in daily energy, so that data was kept.

## Use in the simulation
For every seed the stations file gets, per station with PV, the 24 hourly `power_scaled` values of each of the seed's dates in simulation order, multiplied by `pv_factor` (see [Energy Storage System](./ess_doc.md)).

Next Chapter [Energy Storage System](./ess_doc.md).
