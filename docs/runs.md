# How runs are stored

[README](../README.md) · [Usage](usage.md) · [Configuration](configuration.md) · [The report](report.md) · **How runs are stored** · [DuckDB guide](duckdb.md) · [Run it every day](scheduling.md) · [Email alerts](email-alerts.md) · [Slack alerts](slack-alerts.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)

Each time you use `chd run`, the tool saves a new run in a DuckDB file on your computer. This page explains how runs are kept, and what is inside the file.

## DuckDB runs inside chd

DuckDB is a database that runs inside the `chd` program itself. There is no database server to install, start or connect to. It is installed with `chd`, so there is nothing more to install.

- **One local file.** The whole database is one file on your disk. Each run adds to it, and older runs stay in it.
- **Nothing is uploaded.** The tool never sends the file anywhere.
- **No credentials inside.** The file holds report data, e.g., component names and daily values. It never holds your credential. Treat it with the same care as the reports.

## Where the file is

| You ran `chd` with | The file is |
|---|---|
| no profile | `./data/chd.duckdb` |
| `--profile prod` or `CJA_PROFILE=prod` | `~/.cja/orgs/prod/chd.duckdb` |
| `--config` with `CJA_PROFILE=prod` | `./data/chd.duckdb`, because `--config` wins over `CJA_PROFILE`. The commands that only read the database have no `--config`, so give them `--db data/chd.duckdb`. |
| `--db some/file.duckdb` | that file |

With profiles, data from different organizations never shares a file. Runs for different data views of one organization go into the same file. To keep them apart, give each data view its own file with `--db`.

## How runs work

- **Run numbers.** Runs are numbered 1, 2, 3 and so on, in the order you make them. A run that `chd import` copies into a file can get a new number, so a higher number does not always mean a newer run. The tool goes by the run date and the start time where the order counts, e.g., in `latest_runs`. The number appears in the report's file name, e.g., `chd_my_data_view_2026-11-07_run3.html`.
- **Each run is complete.** A run holds its own copy of everything its report needs, including all 92 days of data, even when those days overlap with an earlier run. Runs never share or merge data. If you run twice on the same day, you get two runs, and their numbers can differ a little if Adobe was still processing data in between.
- **A run never changes.** The tool never changes or overwrites an earlier run's data. The one thing you can add is another Individual Component Summary pair, with `chd individual`.
- **Status.** A run starts as "running" and ends as "ok", "partial" or "failed". A run that you stop with Ctrl-C is "failed", and its issues name each component that it did not read. A run that stopped in another way, e.g., because you closed the window, stays "running". After `chd individual`, the status follows the issues that the run holds: "partial" while it holds an issue, and "ok" when it holds none. So an "ok" run becomes "partial" when the new pair had problems. A "partial" run becomes "ok" when the new pair replaced an empty pair that held its only issues. A run that read no component value is "failed", also when the Individual Component Summary pair stored data, because the pair checks no component. Such a run stays "failed" after `chd individual`. A run that you stopped with Ctrl-C stays "failed" while its issues say that it did not read everything. Otherwise a "failed" run becomes "partial" when the new pair stored data.
- **Listing and rebuilding.** `chd runs` lists every stored run, with the highest run number first. `chd render --run 3` rebuilds the report for run 3 from the file, with no calls to Adobe. A rebuilt report uses the current version of the page design.
- **Size.** One run of a data view with about 400 components takes about 3 MB. The file grows until you delete runs.
- **Earlier runs in the report.** Each report lists the earlier runs of the same data view and segment in the file, with their alerts. A report you rebuild with `chd render` lists the runs in the file at that time, so a deleted run is not listed. See [The report](report.md#earlier-runs).

## Deleting runs

`chd prune` deletes the runs you choose. See [Usage](usage.md#prune) for its options.

- It deletes each run from every table at once. If any part fails, nothing is deleted.
- The file does not get smaller afterwards, but DuckDB reuses the freed space for new runs.
- Run numbers are never reused, so a new run never gets the number of a deleted one. Only `chd import` can bring a run with such a number back into the file.
- Reports that are already written stay in the reports folder.

To start over, delete the file. To keep a copy of the runs first, run `chd export --out FOLDER`. See [Usage](usage.md#export-and-import).

## What is inside

Every row carries its run number, `run_id`. The tables are:

| Table | What it holds, for each run |
|---|---|
| `runs` | Data view ID and name, segment, run date, whether `--date` set the run date, time zone, the version of `chd`, status, start and end times, and the days of `--lag-days` |
| `datasets` | The ID, name and type of each dataset of the data view's connection |
| `left_out` | The ID, name and kind of each component that `--include` or `--exclude` left out of the run |
| `components` | The dimensions and metrics that were checked, with their names, groups and Adobe's metric types, and the components that each derived field is built from |
| `daily_values` | One row per component per day: the value, Adobe's expected value and range, and whether Adobe flagged it |
| `pairs` | The Individual Component Summary pairs: one dimension by one metric each. Pair 1 comes from `chd run`, and `chd individual` adds more |
| `top_items` | The top 100 values of each pair, for yesterday and for the 90 days before |
| `issues` | Anything that could not be read, with the reason |
| `schema_version` | The version of this layout |
| `views_version` | The version of the views and the macros |

The file also holds two views and four table macros for your own SQL: `latest_runs`, `component_days`, `alerts()`, `data_view_events()`, `dataset_events()` and `anomaly_days()`. They follow the same rules as the report. The [DuckDB guide](duckdb.md) explains them, with recipes.

## Layout versions

When a new version of the tool changes the tables, it refuses a file made with the old tables. It never changes the tables of an old file. You start a new file and copy the old runs into it with `chd import`:

```
mv data/chd.duckdb data/chd-old.duckdb
chd import data/chd-old.duckdb
```

On Windows, use `ren data\chd.duckdb chd-old.duckdb` for the first line. The old file stays as it was, so you can keep it as a backup or delete it.

- `chd import` copies each table by column name. A column that only the new layout has stays empty for the old runs.
- It reads layout 1 and newer. Layout 1 came with version 0.1.0, the first release.
- If a later layout cannot take the runs of an older one, the changelog for that release says so.

See [Usage](usage.md#export-and-import) for both commands, and [Troubleshooting](troubleshooting.md#the-database-was-made-by-a-different-version) for the message.

When a new version of the tool changes only the views or the macros, e.g., to fix an alert rule, you keep your file. The next `chd run`, `chd individual`, `chd prune` or `chd import` replaces the views and the macros, and your stored runs then follow the new rules. `chd render` and `chd runs` open the file read-only, so they do not replace them. If you go back to an older version of the tool, its next write puts back its own views and macros.

## Looking inside

Open the file with the DuckDB command line tool, version 2.0 or newer:

```
duckdb -readonly data/chd.duckdb -c "from latest_runs"
```

`-readonly` means a query can never change data. The [DuckDB guide](duckdb.md) covers this in depth.
