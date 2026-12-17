# Changelog

This file lists the changes in each release. The version numbers follow [Semantic Versioning](https://semver.org/). Until 1.0.0, a minor release, e.g., 0.2.0, may change the database layout or the command options. A patch release holds fixes and additions that break nothing. When a release changes the database layout, the tool asks you to start a new database file, and this file says so.

## 0.1.0 (2026-12-17)

The first release. `chd` checks the health of a Customer Journey Analytics data view. It started as a copy of [aa-health-duckdb](https://github.com/brian-a-au/aa-health-duckdb) 0.2.1, which checks an Adobe Analytics report suite.

**What carries over from aa-health-duckdb**

- One DuckDB file keeps every run. One HTML file shows the report, with the alert sliders, the anomaly methods and the Individual Component Summary.
- `chd alerts` and the example email and Slack scripts print the rows of the `alerts` macro.
- The credential lookup follows the Adobe credentials standard, version 1, with the CJA names: the `CJA_PROFILE` variable and profiles in `~/.cja/orgs/<name>/`.

**What is different from aa-health-duckdb**

- The tool reads the Customer Journey Analytics API at `cja.adobe.io`. Sign-in needs no login company, so there is no `--company` option.
- `--data-view` takes the place of `--rsid`, and `--all-data-views` the place of `--all-suites`. `--segment` keeps its name. `chd dataviews` and `chd segments` list the data views and the segments.
- A run checks every dimension and metric of the data view. A dimension is counted by its instances, which are the events where it has a value. One report of the dimension gives the Occurrences of each day, less those of the item "No value". This is how Adobe Analytics counts an eVar, and it needs no segment, so it works also for a credential that may not use segments.
- Each component is tagged by where its data comes from: a standard component, an event, summary, lookup or profile dataset, or a derived field. The report groups the components by dataset first and by kind second.
- The components of lookup and profile datasets and the standard time dimensions raise no alert by default. `--alerts-for` turns their alerts on.
- The weekday average of a component that started to collect data less than 12 weeks before the day is the average of its own weeks, not the sum divided by 12. A new component with a steady value is then not a large spike for 12 weeks. Until a component has 4 weeks of data, it has no weekday average, so it is never a large drop or spike. A drop to zero still counts. aa-health-duckdb divides by 12 in every case.
- A value that Adobe sends as null, or as something that is not a number, loses only that day of that component. The other components of the same request keep their values, and the report lists the missing day.
- A derived field's alert is listed under a component that the field is built from, when that component alerts on the same day, so that one break counts once. The `alerts` macro, `chd alerts` and the example scripts name it in the field `also`. The `components` table has the column `built_from`. The tiles, the calendar and the Earlier runs table count the break once.
- A dataset event says when most components of one dataset alert on the same day, e.g., because the dataset stopped. The report, `chd alerts`, the example email and Slack scripts and the new `dataset_events` macro give it.
- The report and `chd run` name the components whose ID changed since the run before. A new ID is matched to a gone one by kind and schema path.
- `chd run` has `--include` and `--exclude` to choose components by ID, name or schema path, and `--dry-run` to print what a run would check and how many requests it would make. The report lists the components that these options left out.
- The report shows the daily events of each dataset above the component tables, from the standard Dataset ID dimension.
- `chd run --lag-days` moves the run date back for data that lands late, e.g., a summary dataset that lands after midnight. The report says so under the run date.
- `chd check --data-view` also tests the report that counts a dimension. `chd run` prints a warning when Adobe refuses it.
- A dimension has no expected values from Adobe's anomaly detection, because Adobe gives them only with a daily trend of a metric. The local anomaly methods flag the dimensions too.
- The default dimension of the Individual Component Summary is the page name field, else a dimension named Page, else the first dimension that is not a time dimension.
- The Individual Component Summary has no browser and device tables, because their item IDs exist only in Adobe Analytics.
- Every value shows as a plain number. The CJA API does not say which currency a metric uses, so the report shows no currency sign.
