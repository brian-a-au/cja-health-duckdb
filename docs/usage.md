# Usage

[README](../README.md) · **Usage** · [Configuration](configuration.md) · [The report](report.md) · [How runs are stored](runs.md) · [DuckDB guide](duckdb.md) · [Run it every day](scheduling.md) · [Email alerts](email-alerts.md) · [Slack alerts](slack-alerts.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)

This page describes every `chd` command, with its options and exit codes. Add `--help` to any command to see its options. If you work from a clone of the repository instead of an installed tool, put `uv run` in front of each command, e.g., `uv run chd check`.

## Contents

- [A typical session](#a-typical-session)
- [Options that every command shares](#options-that-every-command-shares)
- [How IDs and names are matched](#how-ids-and-names-are-matched): what `--data-view` and the other options accept
- [check](#check): test the sign-in and access
- [config](#config): show where the credential comes from, with no API calls
- [dataviews and segments](#dataviews-and-segments): list what the credential can see
- [run](#run): fetch data and write the report
- [individual](#individual): add a dimension by metric pair to a stored run
- [render](#render): rebuild a report with no API calls
- [alerts](#alerts): print the alerts of stored runs as text, JSON or CSV
- [runs](#runs): list stored runs
- [prune](#prune): delete stored runs
- [export and import](#export-and-import): back up stored runs, or copy them into another file
- [Exit codes](#exit-codes)
- [Defaults](#defaults)

## A typical session

```
chd config                         # which credential does the tool find?
chd check                          # does the sign-in work?
chd dataviews                      # which data views can it see?
chd check --data-view "My Data View"  # does it have full access to this data view?
chd run --data-view "My Data View"    # fetch, store and write the report
chd individual --run 1 --dimension "Page Name" --metric "Orders"
chd runs                           # list what is stored
```

## Options that every command shares

| Option | What it does |
|---|---|
| `--profile NAME` | Chooses the profile in `~/.cja/orgs/NAME`. The commands that sign in use its credential, `config.json`. The commands that read or write runs use its database, `chd.duckdb`, unless `--db` names another file. `run` and `individual` use both. You can put it before or after the command. `CJA_PROFILE` sets it too. See [Configuration](configuration.md). |
| `--config PATH` | Uses this credential file. It wins over `CJA_PROFILE`, the credential variables, the `.env` file and `./config.json`. It cannot be used with `--profile`. For the commands that sign in. |
| `--db PATH` | Uses this database file. For the commands that read or write a database. |
| `--verbose` | Writes debug detail to stderr. Put it before the command, e.g., `chd --verbose run ...`. |
| `--version` | Prints `chd` and the version of the installed tool, e.g., `chd 0.1.0`, and exits with 0. It runs no command, looks for no credential and makes no file. Use it without a command, e.g., `chd --version`. |

The commands that sign in are `check`, `dataviews`, `segments`, `run` and `individual`. Each of them first prints where the credential came from, e.g., "Signed in using profile prod". The others never call Adobe. `runs`, `render`, `alerts` and `export` only read the database. `prune` deletes runs from it, and `import` adds runs to it. Only `run` and `import` create a new database. The other commands stop when the file does not exist. When `run` stops before it stores a run, e.g., because the sign-in fails, it removes the new file again, and the folders it made for it.

A `~` at the start of a path means your home folder, e.g., `--db "~/chd/chd.duckdb"`. This holds for `--db`, `--out`, `--config` and the source of `import`, also when the shell leaves the `~` as it is, e.g., in quotes or in a scheduled job.

Where a command takes a data view, segment, dimension or metric, it accepts an ID or a name. See [How IDs and names are matched](#how-ids-and-names-are-matched).

## How IDs and names are matched

`--data-view` and `--segment` take an ID or a name. The tool reads the list of data views or segments from Adobe and picks one this way:

1. If the text is exactly the ID of an item, the tool uses that item. The case must match, e.g., `dv_abc` does not match the ID `DV_ABC`. Spaces before or after the text are not ignored here.
2. Otherwise, the tool looks for an item with that name. The case does not matter, and spaces before or after the name are ignored, e.g., `--data-view " my data view "` matches the data view named "My Data View".
3. If two or more items have that name, the tool stops and lists their IDs. Give one of the IDs instead.
4. If nothing matches, the tool stops. For a data view, it tells you to run `chd dataviews`. For a segment, it tells you to run `chd segments --data-view` with the data view.

A segment ID that is not in the list still works. The tool uses the text as it is when it has the shape of a segment ID: "s", digits, "_", then letters or digits, e.g., `s300_5f1a2b9c`. The list from Adobe may leave out a segment that the credential can still use. A name that is not in the list still stops the tool.

`--dimension` and `--metric` follow the same steps, with two differences:

- The ID matches in any case, and spaces before or after it are ignored.
- You can leave out the start of the ID, e.g., `occurrences` for `metrics/occurrences`.

When nothing matches a dimension or metric, the tool asks for the component ID or the name shown in Analysis Workspace.

With several `--data-view` options, `chd run` matches each one before it checks any data view. If one does not match, the command stops and checks no data view. A data view that you give twice, e.g., once by ID and once by name, is checked once.

`chd alerts` and the example script [`send_alerts.py`](email-alerts.md) do not look up names, because they never call Adobe. They take only data view IDs and segment IDs, and they must match exactly.

### Compared with cja_auto_sdr

[cja_auto_sdr](https://github.com/brian-a-au/cja_auto_sdr) also takes a data view ID or a name. Both tools first look for the exact ID, with the case as you typed it. Then both look for the name in any case. They differ in these ways:

- When two data views have the same name, cja_auto_sdr uses all of them by default. `chd` stops and asks for the ID.
- cja_auto_sdr has the option `--name-match` with the values `exact`, `insensitive` and `fuzzy`. The default is `insensitive`, which matches the name in any case. `exact` needs the same case, and `fuzzy` also accepts a name that is spelled almost the same. With `exact` or `fuzzy`, cja_auto_sdr also stops when two data views have the same name. `chd` has no such option.
- `chd` ignores spaces before or after the name. cja_auto_sdr does not.

## check

Tests the sign-in, and what the credential can see.

```
chd check
chd check --data-view "My Data View"
```

| Option | What it does |
|---|---|
| `--data-view` | A data view, by ID or name, to check in more detail. See [How IDs and names are matched](#how-ids-and-names-are-matched). |
| `--format` | `text` for a person (default), or `json` for a program. |

Without `--data-view`, it prints how many data views the credential can see. With `--data-view`, it counts the metrics and dimensions of the data view, tests anomaly detection, and tests the report that a run uses to count a dimension. Each test is one report request. When something is missing, it explains the fix in plain words. Run it before your first full run, and after any change in the Adobe Admin Console.

It exits with 0 when every check passed. A credential that sees no data views passes too, because a credential with access can see none, and the command says how to add data views to the product profile. It exits with 5 when access to the data view is limited, or when a check could not be run. It exits with 1 when the sign-in fails, or when another error stops the check, e.g., a network error. See [Exit codes](#exit-codes).

When `--data-view` matches no data view that the credential can see, or matches the name of more than one data view, the command prints its usage and the error on stderr, and exits with 2. This is a wrong option and not a result of the test, so `--format json` prints no JSON in this case. E.g., `chd check --data-view nope` ends with "chd check: error: No data view has the ID or name 'nope'. Run chd dataviews to list them."

With `--format json`, the command prints one JSON object. It holds two results, because one can work while the other fails:

- `sign_in` is the request for a token to Adobe's sign-in service.
- `product_access` is the one call to Customer Journey Analytics that shows access, the first page of the data view list, and the checks that the command makes after it, e.g., the count of the data views.

Each result has `ok`, `code` and `message`. `ok` is `null` when the step did not run, e.g., `product_access` after a failed sign-in. `code` names the failure:

| Code | Result | Meaning |
|---|---|---|
| `bad_client_id` | `sign_in` | Adobe does not know the client ID. |
| `bad_secret` | `sign_in` | Adobe rejected the secret. |
| `scopes_rejected` | `sign_in` | Adobe rejected the scopes. |
| `sign_in_failed` | `sign_in` | The sign-in failed for another reason. The message names the HTTP status and holds Adobe's own text, e.g., `Adobe answered HTTP 400: The client is not allowed to use this grant`. It also covers HTTP 429 or a 5xx status that the sign-in service still answered after 3 tries. The message then names the status and says that the cause can be at Adobe, so the credential may be right. |
| `no_product_access` | `product_access` | The sign-in worked, and Customer Journey Analytics answered HTTP 401 or 403. With `--data-view`, this also covers a data view whose dimensions and metrics the credential cannot see, a data view where the credential may not use anomaly detection, and a data view where Adobe refuses the report that counts a dimension. |
| `product_check_failed` | `product_access` | The sign-in worked, and Customer Journey Analytics answered, but the answer shows neither access nor missing access. This is HTTP 429 or a 5xx status that is still there after the tries, another 4xx status than 401 and 403, or an answer that the tool could not read. The message names the HTTP status, or says that the tool could not read the answer. It also covers a second sign-in during the checks that failed, e.g., after the token ran out, when the sign-in service answered. The message then starts with "The tool could not sign in again during the checks." and gives the reason. |
| `unreachable` | either | No answer came, e.g., the connection failed or timed out. For `sign_in`, it also means that the answer did not come from Adobe's sign-in service. A second sign-in during the checks that gets no answer, or an answer that did not come from Adobe, is `unreachable` for `product_access`. |

A message holds at most 200 characters of text from Adobe. Before it cuts the text, the tool replaces the secret and the token with `****` and shows the client ID masked. The tool's own words around the text do not count toward the 200 characters.

`ok` at the top is true only when the exit code is 0. When a check after the sign-in fails, `product_access` has `ok` false, and its `message` is the last line of `details`, which says what is wrong. `source` names where the credential came from. `details` holds the lines that the text format prints after the sign-in, e.g., "Data views visible: 12". The exit code is the same as for the text format. The JSON never holds the secret or the client ID. When the tool finds no credential, it prints the error on stderr and no JSON. Use [`chd config`](#config) for that case.

```json
{
  "schema": "adobe-credentials/v1/live-test",
  "tool": "cja-health-duckdb",
  "tool_version": "0.1.0",
  "product": "cja",
  "ok": false,
  "source": {"kind": "flag_profile", "name": "profile prod"},
  "sign_in": {"ok": false, "code": "bad_secret", "message": "Sign-in failed: the client secret is wrong. ..."},
  "product_access": {"ok": null, "code": null, "message": null},
  "details": []
}
```

## config

Shows which credential the tool finds, and where it comes from. It makes no call to Adobe, so it works without a network.

```
chd config
chd config --profile prod
chd config --format json
```

| Option | What it does |
|---|---|
| `--format` | `text` for a person (default), or `json` for a program. |

It prints:

- the source of the credential, e.g., "profile prod", with the path of its file
- the organization ID, the scopes, and the client ID with only its first 4 and last 4 characters, e.g., `1a2b****9y0z`
- whether the secret is set. A secret that is set shows as `****`. No part of it is printed.
- each source that holds a value and is not used, with the keys it lacks when it is partial
- each problem, e.g., a missing key
- each warning that the other commands print on stderr. See [Notices and warnings](configuration.md#notices-and-warnings).

It exits with 0 when the tool finds a whole credential, and with 1 when it does not. A profile together with `--config` is a problem here too, with exit code 1.

With `--format json`, the keys are `ok`, `profile`, `sources`, `credential`, `problems`, `notices` and `warnings`. `credential` holds `org_id`, the masked `client_id`, `secret_set` as true or false, and `scopes`. Each source has a `kind`: `flag_profile` for `--profile`, `profile_variable` for `CJA_PROFILE`, `flag_config` for `--config`, `default_config` for `./config.json`, `environment` for either set of variables, or `dotenv` for the `.env` file. Each problem has a `code`:

| Code | Meaning |
|---|---|
| `no_credential` | No source holds any of the four values. |
| `file_unreadable` | The profile, the `--config` file or `./config.json` cannot be used. The file named by `--config` does not exist, or a file cannot be read, is not valid JSON or does not hold one JSON object. The message names the file and the problem. The tool stops there and does not use a source after it. |
| `partial_source` | The source that the tool uses lacks one or more of the four keys. `missing` names them. The source is in `sources` with `skipped` set to `partial`. |
| `variable_forms_differ` | A name is set with and without `CHD_` in front, e.g., `CHD_SECRET` and `SECRET`, with different values. |
| `profile_not_found` | The profile does not exist. |
| `invalid_profile_name` | The profile name is not valid. |
| `profile_and_config_both_given` | The command got a profile and `--config`. |

## dataviews and segments

List what the credential can see, with the ID and the name of each item, sorted by name.

```
chd dataviews
chd segments --data-view "My Data View"
```

| Option | What it does |
|---|---|
| `--data-view` | For `segments` only, and required. The data view, by ID or name. See [How IDs and names are matched](#how-ids-and-names-are-matched). |

`segments` lists the segments you can use with that data view, shared ones included.

When the credential sees no data views, `dataviews` says how to add data views to the product profile and exits with 0, because a credential with access can see none.

## run

Fetches 92 days of data, stores it as a new run, and writes the HTML report.

```
chd run --data-view "My Data View"
chd run --data-view my_data_view --segment "Mobile visits"
chd run --data-view my_data_view --dimension "Page Name" --metric "Orders"
chd run --data-view my_data_view --date 2026-11-07 --out ./reports/
chd run --data-view my_data_view --data-view "Other Data View"
chd run --all-data-views
chd run --data-view my_data_view --dry-run
chd run --data-view my_data_view --exclude "variables/_acme.debug*" --alerts-for lookup
```

| Option | What it does |
|---|---|
| `--data-view` | The data view, by ID or name. See [How IDs and names are matched](#how-ids-and-names-are-matched). Give it more than once to check several data views. You need `--data-view` or `--all-data-views`, but not both. |
| `--all-data-views` | Checks every data view the credential can see, in the order of their names. |
| `--segment` | A segment, by ID or name. Every request is filtered by it. With several data views, the tool looks up the segment again for each data view. |
| `--dimension`, `--metric` | The first Individual Component Summary pair. Each takes a full ID (`variables/page`), a short ID (`page`) or a name (`"Page Name"`). Any dimension or metric of the data view works. The default metric is Occurrences. The default dimension is the page name field (`web.webPageDetails.name`), else a dimension named Page or Page Name, else the first dimension by name that is not a time dimension such as Day. A value you give must be in the data view. When the data view has no dimension that fits, the run asks for `variables/page` anyway. The pair then records an issue, and the components are still checked. |
| `--date` | Treats this date as today, e.g., `2026-11-07` to repeat an earlier day. Write it as YYYY-MM-DD. It cannot be after today in the data view's time zone, because that day's data is not complete. By default, today is today in the data view's time zone. With `--date`, the report says so under the run date, and it names the day before that date instead of saying "yesterday". |
| `--lag-days` | How many days late the data of the data view lands, from 0 to 7. The default is 0. With 1, the run date moves back one day, so the last day the run checks is the day before yesterday. Use it for data that is loaded in batches, e.g., a summary dataset that lands after midnight. The report says so under the run date. With `--date`, the run date moves back from that date. |
| `--change-alert` | Where the report's large drop slider starts: 10 to 100, in steps of 5. The default is 30. The slider shows it as a negative change, e.g., 30 is -30%. See [The report](report.md#the-large-drop-and-spike-sliders). |
| `--spike-alert` | Where the report's large spike slider starts: 10 to 200, in steps of 10. The default is 50. See [The report](report.md#the-large-drop-and-spike-sliders). |
| `--anomaly-method` | How the report finds unusual values: `adobe`, `weekday-median`, `weekday-iqr` or `weekday-trend`. The default is `adobe`, which uses Adobe's anomaly detection. The other three compute the expected range from the daily values of the run, with no extra requests to Adobe. The variable `CHD_ANOMALY_METHOD` can set another default. See [The report](report.md#anomaly-detection-methods) and [Set the anomaly method once](#set-the-anomaly-method-once). |
| `--anomaly-sensitivity` | How wide the expected range of a local anomaly method is: `low`, `normal` or `high`. The default is `normal`. `low` makes the range wider, so fewer values are flagged. `high` makes it narrower, so more values are flagged. It works only with `weekday-median`, `weekday-iqr` or `weekday-trend`. With `adobe`, any value other than `normal` stops the command with an error, because Adobe returns its own range. The variable `CHD_ANOMALY_SENSITIVITY` can set another default. See [The report](report.md#the-sensitivity-of-the-local-methods). |
| `--out` | The folder for the HTML report. The default is `./reports/`. |
| `--batch-size` | How many columns go into one trend request, from 1 to 100. The default is 20. |
| `--workers` | How many requests run at the same time, from 1 to 16. The default is 8. The tool starts no more than 12 requests in any 6 seconds. |
| `--include` | Checks only the components that match this pattern. The pattern is matched, in any case, against the ID, the name and the schema path of each component. `*` stands for any text, e.g., `"variables/web.*"` or `"*search*"`. Give it more than once for several patterns. Without it, every component is checked. |
| `--exclude` | Never checks the components that match this pattern. It is matched in the same way as `--include`, and it wins over `--include`. Give it more than once for several patterns. The report lists the components that `--include` and `--exclude` left out. |
| `--alerts-for` | Lets one more kind of component raise alerts: `lookup`, `profile` or `time`. Without it, the components of lookup and profile datasets and the standard time dimensions, e.g., Day or Hour, show their values but raise no alert. See [What a run checks](#what-a-run-checks). Give it more than once for several kinds. |
| `--dry-run` | Reads the components of each data view and prints each one in its group, with its source and whether it can raise alerts. Then it prints how many requests a run would make. It reads no report and writes no file. |

While it runs, it prints its progress on stderr, e.g., "Daily trends: 12 of 21 requests done." When it ends, it prints the path of the report, the run's status and the number of alerts for yesterday, e.g.:

```
reports/chd_my_data_view_2026-11-08_run12.html
Run 12 for my_data_view finished with status: ok
Alerts for 2026-11-07: 2 unusual values, 1 large drop, 0 large spikes, 0 drops to zero
```

The alerts line uses the `--change-alert` percent for large drops, the `--spike-alert` percent for large spikes and the `--anomaly-method` and `--anomaly-sensitivity` for unusual values. It is left out after a failed run.

### What a run checks

A run checks every metric and every dimension of the data view, also the ones that are hidden from reporting. A metric is counted as itself. A dimension is counted as the number of events where it has a value. Each component gets a source, which says where its data comes from:

- `standard`: a standard component of Customer Journey Analytics, e.g., Sessions, People or Day.
- `event`: a field of an event dataset.
- `summary`: a field of a summary dataset.
- `derived`: a derived field, which is built from other fields.
- `lookup`: a field of a lookup dataset.
- `profile`: a field of a profile dataset.

The report puts the components in groups by dataset first and by kind second, e.g., "Metrics from Web events (event dataset)". The standard components come first. A component of more than one dataset goes into a group of its own.

A derived field's alert is listed under a component that the field is built from, when that component alerts on the same day. So one break counts once, e.g., a page name field that drops and a derived field that cleans it up. The run finds the components that a derived field is built from in the steps of its definition that read a field of a dataset. When several of them alert, the first by ID gets the alert. The tiles, the events, `chd alerts` and the alert email and Slack scripts count the derived field's alert only with that component.

The components of lookup and profile datasets raise no alert by default. Their counts follow the events that join to them, so a drop in them usually repeats a drop in the event data. The standard time dimensions raise no alert by default either, because they count every event. Their values still show in the report. `--alerts-for` turns their alerts on.

The names and the types of the datasets come from the connection of the data view. When the credential cannot read the connection, the groups name each dataset by its ID, and the run records a note. The components are still checked.

### Set the anomaly method once

Two environment variables set the defaults of the two anomaly options:

| Variable | Sets the default of | Values |
|---|---|---|
| `CHD_ANOMALY_METHOD` | `--anomaly-method` | `adobe`, `weekday-median`, `weekday-iqr` or `weekday-trend` |
| `CHD_ANOMALY_SENSITIVITY` | `--anomaly-sensitivity` | `low`, `normal` or `high` |

```
export CHD_ANOMALY_METHOD=weekday-median
export CHD_ANOMALY_SENSITIVITY=high
chd run --data-view my_data_view
```

- `chd run`, `chd individual`, `chd render` and `chd alerts` read them. The alert email script [`send_alerts.py`](email-alerts.md) gets its alerts from `chd alerts`, so it uses them too. A scheduled job that sets them once gives the reports and the email the same method. See [Run it every day](scheduling.md).
- An option on the command line wins over its variable, e.g., `--anomaly-sensitivity normal` with `CHD_ANOMALY_SENSITIVITY=high` gives `normal`.
- Without the option and the variable, the defaults are `adobe` and `normal`. An empty variable counts as not set.
- A value that is not in the list stops the command with exit code 1, before it signs in or opens the database. The message names the variable and the values it takes.
- The sensitivity still works only with a local method, wherever each value comes from. With the method `adobe`, a sensitivity of `low` or `high` stops the command, and the message names the variable that gave it.
- The tool reads them each time a command runs. They are not stored with the run. A report says which method and sensitivity it used, in the header fact "Anomaly detection".

If the run sees more than 20 percent fewer metrics or dimensions than the run before it for the same data view, it prints a warning. The run before is the run of that data view that was made last before this one, also when its run number is higher, e.g., after `chd import`. The warning gives both counts and the usual cause. See [Troubleshooting](troubleshooting.md#fewer-components-than-last-time).

With several data views, the command signs in once and checks the data views one after another. Each data view gets its own run and its own report.

- Before each data view, it prints a line such as "Data view 2 of 3: my_data_view".
- A data view that fails does not stop the others. The command prints the error on stderr, e.g., "Error for my_data_view: ...", and goes on with the next data view.
- A segment, dimension or metric that a data view does not have makes only that data view fail.
- At the end, the command prints one line with the number of data views that ended "ok", "partial" and "failed", e.g., "Checked 3 data views: 2 ok, 0 partial, 1 failed."
- The exit code is the one of the worst data view, e.g., 1 when one data view failed.
- A wrong data view name stops the command before it checks any data view.
- If the tool has to sign in again during the run, and Adobe rejects the credential, the command stops. The data view it was checking is marked "failed". It does not check the rest, because each of them would fail the same way. The command then prints no count line.
- If Adobe's sign-in service only has a temporary problem, e.g., HTTP 503, the tool tries the sign-in 3 times. If it still fails, only the requests that needed it fail, and the run ends "partial". A data view that could not start fails, and the command goes on with the next data view.

With one data view, including `--all-data-views` when the credential sees only one, the command prints neither the "Data view 1 of 1" line nor the last line. To run it every day, see [Run it every day](scheduling.md).

## individual

Adds a dimension by metric pair to a stored run, then writes the report again. It makes 3 requests and takes a few seconds, not a full run. It uses the run's data view, segment and dates.

```
chd individual --run 3 --dimension page --metric revenue
chd individual --run 3 --dimension "Page Name" --metric "Orders"
```

`--run`, `--dimension` and `--metric` are required. `--dimension` and `--metric` work as in `run`. The report's Dimension and Metric dropdowns then switch between all the pairs of the run. `--out`, `--change-alert`, `--spike-alert`, `--anomaly-method` and `--anomaly-sensitivity` work as in `run`.

It stops with an error in these cases:

- The run already holds the same pair, and the pair stored some data. A pair that stored nothing, e.g., the first pair of a failed run, is tried again.
- The run is still marked "running".
- There is no stored run with that number, or no database at the path.

## render

Rebuilds the report of a stored run from the database, with no calls to Adobe. A rebuilt report uses the current version of the page design.

```
chd render --run 3
chd render --run 3 --change-alert 50 --out ./shared/
chd render --run 3 --anomaly-method weekday-median
chd render --run 3 --anomaly-method weekday-median --anomaly-sensitivity low
```

`--run` is required. `--out`, `--change-alert`, `--spike-alert`, `--anomaly-method` and `--anomaly-sensitivity` work as in `run`.

The anomaly method and its sensitivity are chosen each time a report is written. They are not stored with the run. So you can write the report of any stored run again with another method or sensitivity, e.g., to compare the flags of `weekday-median` with Adobe's, and no new requests go to Adobe. This also works for a run whose credential may not use Adobe's anomaly detection. See [Troubleshooting](troubleshooting.md#limited-access). `render` only reads the database, so it works while a `duckdb -readonly` session has the file open.

## alerts

Prints the alerts of stored runs, with no calls to Adobe. It finds them by the same rules as the report and the alert line of `chd run`, because it reads them with the [`alerts()` macro](duckdb.md#alertsrun-threshold--030-spike_threshold--050-min_usual--10-for_day--null-method--adobe-sensitivity--normal). The alerts are for the day before the run date. Use it to read the alerts in a terminal, to put them in an email, or to give them to another program.

```
chd alerts --run 2
chd alerts --data-view my_data_view
chd alerts --data-view my_data_view --data-view other_data_view --segment s300_mobile
chd alerts --all-data-views --format json
chd alerts --all-data-views --format csv > alerts.csv
chd alerts --data-view my_data_view --change-alert 27.5 --anomaly-method weekday-median
```

| Option | What it does |
|---|---|
| `--run` | Prints the alerts of this stored run. The run must have ended "ok" or "partial". |
| `--data-view` | A data view ID, as `chd runs` lists it. Prints the alerts of the latest run of the data view that ended "ok" or "partial", which is the run that the view [`latest_runs`](duckdb.md#latest_runs) holds. Give it more than once for several data views. They come in the order you give them, and each data view comes once. |
| `--all-data-views` | Prints the alerts of the latest run that ended "ok" or "partial" of every data view in the database, in the order of the data view names. |
| `--segment` | With `--data-view` or `--all-data-views`, uses the latest runs with this segment ID. Without it, the command uses the runs without a segment. It does not work with `--run`, because a run already has its segment. The command then exits with 2. |
| `--format` | `text`, the default, for a person or the body of a plain email. `json` or `csv` for another program. See [The formats](#the-formats). |
| `--every-alert` | In the text, lists every alert of a data-view-wide event, not only its first 5. JSON and CSV always hold every alert. See [Data view events in the output](#data-view-wide-events-in-the-output). |
| `--new-only` | Lists only the alerts that are new on the day, in every format. Each data-view-wide event keeps its line, also when none of its alerts is new, so a problem that started earlier is still named. See [Only the new alerts](#only-the-new-alerts). |
| `--change-alert` | A large drop is a value more than this percent below the weekday average. The default is 30. Any percent above 0 and up to 100 works, e.g., `27.5`, because there is no slider here. |
| `--spike-alert` | A large spike is a value more than this percent above the weekday average. The default is 50. Any percent above 0 and up to 200 works. |
| `--anomaly-method`, `--anomaly-sensitivity` | Work as in `run`, with the same defaults and the same variables `CHD_ANOMALY_METHOD` and `CHD_ANOMALY_SENSITIVITY`. With `adobe`, `low` or `high` stops the command with exit code 1. See [Set the anomaly method once](#set-the-anomaly-method-once). |
| `--date` | Checks the runs as if today were this date (YYYY-MM-DD) in the time zone of each data view. Without it, today comes from the clock of the computer, in the time zone of each data view. It only decides whether a run is old, see [Old runs](#old-runs). |

You need one of `--run`, `--data-view` or `--all-data-views`. When a data view has no finished run, the command says so on stderr, e.g., "holds no finished run of my_data_view without a segment". It still prints the alerts of the other data views, and exits with 1.

### Only the new alerts

An alert is new when it started on the day of the alerts. With `--new-only`, the counts line counts only the new alerts, and the next line says "Only the alerts that are new on 2026-11-16 are listed." A data-view-wide event keeps its line, so a data view whose data stopped 6 days ago still gets one line each day. When none of the alerts of an event is new, the line after it says "None of its alerts are new on 2026-11-16." In the JSON, every event stays as it is, with its `new` count, and the list of alerts holds only the new ones. The exit code is 4 when no alert is new.

### Old runs

A run is old when its alerts are for a day before yesterday in the time zone of its data view. This happens when the runs after it failed, or when no run was made, e.g., because a daily job stopped. The text then has a warning line under the heading of the run, e.g.:

```
Warning: The latest finished run of my_data_view has the alerts of 2026-11-13, but yesterday was 2026-11-16 in the time zone of the data view. 2 later runs of it failed.
```

For a run that `--run` chose, the line starts with the run, e.g., "Run 3 of my_data_view has the alerts of", because it may not be the latest run. The last sentence counts the runs of the same data view and segment that ended "failed" after the old run. A run that is still "running" does not count. The time zone is the one stored with the run, so the computer's own time zone does not matter. When the computer does not know the time zone, the command does not say whether the run is old. An old run does not change the exit code.

The command opens the database read-only, so it works while a `duckdb -readonly` session has the file open. While `chd run` or another command writes to the file, it stops with "is in use by another program". It uses the rules of the version of `chd` that you run, also on a file that an older version wrote. Such a file keeps the views and macros of that version, e.g., an `alerts()` macro without `sensitivity`. The command makes the current views and macros for its own use and leaves the file as it is.

### The formats

`text` starts with the rules in use. Then it gives each run a heading with its number, data view and status, the same alert line that `chd run` prints, a line that counts the new alerts, and one line for each alert. A run without alerts has only its heading and its alert line. A run with a data-view-wide event starts its alerts with the event. See [Data view events in the output](#data-view-wide-events-in-the-output).

Each alert line ends with since when the alert has held: "new on" the day for an alert that started on that day, e.g., "new on 2026-11-11", else the day it started and the number of days, e.g., "since 2026-11-09, 3 days". When the day before cannot be judged, the line says "or earlier" and "at least", e.g., "since 2026-11-05 or earlier, at least 7 days". [The report](report.md#new-and-ongoing-alerts) explains when that happens. The new alerts come first, in all three formats. The others follow in the order of the `alerts()` macro. A character in a name that could change how a terminal shows the text, e.g., a line break, shows as `?`. For the Web Store data view, which has a data-view-wide event of 10 large spikes:

```
A large drop is more than 30% below the weekday average, and a large spike is more than 50% above it. The weekday average is the average of the same weekday in the 12 weeks before. A component that started later is averaged over its own weeks. Adobe's anomaly detection flags the unusual values.

Run 2, Web Store (dv_webstore), status ok
Alerts for 2026-11-11: 3 unusual values, 0 large drops, 10 large spikes, 0 drops to zero
1 of these alerts is new on 2026-11-11.
Data-view-wide event: 10 of the 15 components that collected data had a value more than 50% above the weekday average on 2026-11-11. For 4 of them, this started on 2026-11-07. For the other 6, it started on other days.
- large spike: Custom Link Instances (metrics/customlinkinstances), weekday average 12.08, actual 41, change +239.3%, since 2026-11-09, 3 days
- large spike: Page (variables/page), weekday average 4,848.50, actual 8,172, change +68.5%, since 2026-11-07, 5 days
- large spike: Cart Views (metrics/cartviews), weekday average 141.50, actual 270, change +90.8%, since 2026-11-10, 2 days
- large spike: Checkouts (metrics/checkouts), weekday average 66.83, actual 203, change +203.7%, since 2026-11-08, 4 days
- large spike: Units (metrics/units), weekday average 490.83, actual 838, change +70.7%, since 2026-11-10, 2 days
5 more alerts of this event are not listed. Add --every-alert to list them.
Other alerts:
- unusual: Exit Link Instances (metrics/exitlinkinstances), weekday average 2.42, actual 8, expected 2.51, change +231.0%, new on 2026-11-11
- unusual: Cart Additions (metrics/cartadditions), weekday average 140.08, actual 230, expected 77.06, change +64.2%, since 2026-11-09, 3 days
- unusual: Orders (metrics/orders), weekday average 18.33, actual 35, expected 20.91, change +90.9%, since 2026-11-10, 2 days
```

For Test Site, whose values fall every day, a large drop reads "since 2026-11-05 or earlier, at least 7 days".

#### Data-view-wide events in the output

A data-view-wide event is a group of at least 10 alerts of the same kind that covers at least half of the components that collected data in the run, e.g., when the data of the whole data view stopped. [The report](report.md#data-view-wide-events) explains the rule. In the text, each event gets one line that starts with "Data-view-wide event:". The line says how many components have the alert, since when, and how many share that start. The first 5 alerts of the event follow, and a line counts the others. `--every-alert` lists all of them. After the events, "Other alerts:" lists the alerts that are not part of an event, in full.

For Mobile App, whose data stopped, the text is 12 lines in place of 360:

```
Run 4, Mobile App (dv_mobileapp), status partial
Alerts for 2026-11-11: 0 unusual values, 0 large drops, 0 large spikes, 356 drops to zero
0 of these alerts are new on 2026-11-11.
Data-view-wide event: 356 of the 356 components that collected data had a value of 0 on 2026-11-11. For 330 of them, this started on 2026-11-05. For the other 26, it started on other days.
- dropped to zero: Link Clicks (metrics/linkclicks), weekday average 112,750.75, actual 0, change -100.0%, since 2026-11-05, 7 days
...
351 more alerts of this event are not listed. Add --every-alert to list them.
```

A dataset event is a dataset with at least 3 alerts of any kind that cover at least half of its components that collected data and can raise alerts, e.g., when one dataset stopped. [The report](report.md#dataset-events) explains the rule. In the text, each dataset event gets one line that starts with "Dataset event:", after the data-view-wide events, e.g., "Dataset event: 12 of the 20 components of Web events (event dataset) that collected data and can raise alerts had an alert on 2026-11-11." Its alerts stay in the list.

JSON and CSV keep one entry for each alert, so a program gets every alert, as before. The JSON adds a list of the events to each run, and an `event` field to each alert. The CSV adds an `event` column at the end.

`json` gives one object with these fields:

- `format_version`: the version of this layout, now 1. It changes only when a field is removed or changes its meaning.
- `runs`: one object for each run, in the order of the text.

Each run has these fields:

- `run_id`, `data_view_id`, `data_view_name`, `segment_id` and `status`, as in the `runs` table. `segment_id` is `null` for a run without a segment.
- `day`: the day of the alerts, as YYYY-MM-DD.
- `method` and `sensitivity`: the anomaly method and sensitivity in use, e.g., `weekday-median` and `high`. `method_name` is the name that the report gives the method, e.g., "Weekday median".
- `threshold` and `spike_threshold`: the percents for a large drop and a large spike, as shares, e.g., `0.3` for 30 percent, as the `alerts()` macro takes them.
- `current_day`: today in the time zone of the data view, or the date of `--date`, as YYYY-MM-DD. It is `null` when the computer does not know the time zone.
- `stale`: `true` when the run is old, see [Old runs](#old-runs). It is `null` when `current_day` is `null`.
- `failed_after`: the number of runs of the same data view and segment that ended "failed" after this run.
- `warning`: the sentence of the warning line for an old run, without "Warning:", or `null`.
- `events`: one object for each data-view-wide event, biggest first. It has the columns of the [`data_view_events()` macro](duckdb.md#data_view_eventsrun-), without `run_id` and `day`, and the field `text`. A run without an event has an empty list.
  - `event`: the kind of alert that the event groups: `zero` for a value of 0, `low` or `high` for a value below or above the expected range, `drop` for a large drop and `spike` for a large spike.
  - `alerts`: the number of alerts in the event.
  - `components`: the number of components that collected data in the run.
  - `since` and `at_least`: the start that most alerts of the event share, as in an alert. `since_alerts` counts the alerts with that start.
  - `new`: the number of alerts of the event that are new.
  - `text`: the line that the text output prints after "Data-view-wide event:".
- `dataset_events`: one object for each dataset event, biggest first. It has the columns of the [`dataset_events()` macro](duckdb.md#dataset_eventsrun-), without `run_id` and `day`, and the field `text`: `dataset_id`, `name`, `type`, `alerts`, `components` and the line that the text output prints after "Dataset event:". A run without a dataset event has an empty list.
- `alerts`: one object for each alert. The new alerts come first, and the others follow in the order of the `alerts()` macro. It has the columns of the macro: `alert`, `anomaly`, `component_id`, `name`, `group`, `metric_type`, `value`, `usual`, `expected`, `pct_vs_usual`, `since`, `days`, `at_least`, `is_new`, `event` and `also`. The run gives the `run_id` and the `day` of the macro.
  - `since`: the day the alert started, as YYYY-MM-DD.
  - `days`: the number of days from `since` to the day of the alerts, both counted.
  - `at_least`: `true` when the day before `since` cannot be judged, so the alert may have started earlier.
  - `is_new`: `true` when the alert started on the day of the alerts. Then `days` is 1 and `at_least` is `false`.
  - `event`: the `event` of the data-view-wide event that the alert belongs to, e.g., `spike`, or `null` for an alert outside an event.
  - `also`: the derived fields whose alerts are listed under this alert, each with its `component_id`, `name` and `alert`. It is an empty list for most alerts. See [What a run checks](#what-a-run-checks).

  Every alert stays in the list, also an alert of an event. The [DuckDB guide](duckdb.md#alertsrun-threshold--030-spike_threshold--050-min_usual--10-for_day--null-method--adobe-sensitivity--normal) explains each column. A run without alerts has an empty list.

Later versions may add fields to the object, to a run and to an alert. A program that reads the JSON should ignore the fields it does not know. A number that is not finite, e.g., a value that Adobe sent as infinity, is `null`. Every character outside ASCII is written as an escape, e.g., `\u65e5` for 日, so the output reads the same in any text encoding. For the same data view, shortened:

```json
{
  "format_version": 1,
  "runs": [
    {
      "run_id": 2,
      "data_view_id": "dv_webstore",
      "data_view_name": "Web Store",
      "segment_id": null,
      "status": "ok",
      "day": "2026-11-11",
      "method": "adobe",
      "method_name": "Adobe",
      "sensitivity": "normal",
      "threshold": 0.3,
      "spike_threshold": 0.5,
      "current_day": "2026-11-12",
      "stale": false,
      "failed_after": 0,
      "warning": null,
      "events": [
        {
          "event": "spike",
          "alerts": 10,
          "components": 15,
          "since": "2026-11-07",
          "at_least": false,
          "since_alerts": 4,
          "new": 0,
          "text": "10 of the 15 components that collected data had a value more than 50% above the weekday average on 2026-11-11. For 4 of them, this started on 2026-11-07. For the other 6, it started on other days."
        }
      ],
      "alerts": [
        {
          "alert": "unusual",
          "anomaly": "high",
          "component_id": "metrics/exitlinkinstances",
          "name": "Exit Link Instances",
          "group": "dimensions",
          "metric_type": "int",
          "value": 8.0,
          "usual": 2.4166666666666665,
          "expected": 2.505854996828865,
          "pct_vs_usual": 2.310344828,
          "since": "2026-11-11",
          "days": 1,
          "at_least": false,
          "is_new": true,
          "event": null
        },
        {
          "alert": "large spike",
          "anomaly": null,
          "component_id": "metrics/customlinkinstances",
          "name": "Custom Link Instances",
          "group": "dimensions",
          "metric_type": "int",
          "value": 41.0,
          "usual": 12.083333333333334,
          "expected": 33.33527533895863,
          "pct_vs_usual": 2.393103448,
          "since": "2026-11-09",
          "days": 3,
          "at_least": false,
          "is_new": false,
          "event": "spike"
        }
      ]
    }
  ]
}
```

`csv` gives one header row and one row for each alert. Each row starts with the fields of its run, as in the JSON, without `warning`, and goes on with the fields of the alert. `at_least` and `is_new` are `true` or `false`, as in the JSON. The column `event` is empty for an alert outside a data-view-wide event. The last column, `also`, names the derived fields listed under the alert, e.g., `dropped to zero: Page type (variables/page_type)`, with a semicolon between two of them. It is empty for most alerts. The CSV has no row for an event. A run without alerts has no row. A value with a comma, a quote or a line break is put in quotes, as CSV does it. Names and IDs come from Adobe, and a spreadsheet such as Excel reads a cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return as a formula and runs it. So the CSV puts a single quote `'` in front of such a text value, e.g., `'=HYPERLINK("x")`, and the spreadsheet shows it as text. Numbers keep their form, also negative ones. When the CSV goes to a terminal and not to a file or a pipe, each character of a text value that could move the cursor or change the colors there is shown as `?`, as in the text format. For the same data view, shortened:

```
run_id,data_view_id,data_view_name,segment_id,status,day,method,method_name,sensitivity,threshold,spike_threshold,current_day,stale,failed_after,alert,anomaly,component_id,name,group,metric_type,value,usual,expected,pct_vs_usual,since,days,at_least,is_new,event,also
2,dv_webstore,Web Store,,ok,2026-11-11,adobe,Adobe,normal,0.3,0.5,2026-11-12,false,0,unusual,high,metrics/exitlinkinstances,Exit Link Instances,dimensions,int,8.0,2.4166666666666665,2.505854996828865,2.310344828,2026-11-11,1,false,true,,
2,dv_webstore,Web Store,,ok,2026-11-11,adobe,Adobe,normal,0.3,0.5,2026-11-12,false,0,unusual,high,metrics/cartadditions,Cart Additions,metrics,int,230.0,140.08333333333334,77.06421405092522,0.641879833,2026-11-09,3,false,false,,
```

### Exit codes of alerts

| Code | Meaning |
|---|---|
| 0 | It printed at least one alert. |
| 4 | The chosen runs have no alerts. |
| 1 | Something is wrong, e.g., there is no such run, or the file is in use. When a data view has no finished run, the command still prints the alerts of the others. |
| 2 | An option is wrong. |
| 141 | The program that reads the alerts closed the output early, e.g., `head`. See [Exit codes](#exit-codes). |

So a scheduled job can send the alerts only when there are any, e.g., with a `mail` program:

```
chd alerts --profile prod --all-data-views > alerts.txt && mail -s "CJA Health alerts" team@example.com < alerts.txt
```

The example script [`send_alerts.py`](email-alerts.md) builds an HTML email from `chd alerts --format json`, and [`send_slack.py`](slack-alerts.md) builds Slack messages from it.

## runs

Lists every stored run with its number, data view, run date, status and how long it took. The run with the highest number comes first. That is the run made last, except after an `chd import` that gave old runs new numbers.

```
chd runs
CJA_PROFILE=prod chd runs
```

## prune

Deletes stored runs from the database. Give `--run` once for each run number, `--before` to delete every run whose run date is before a day, or both. Without either option, it stops with exit code 2 and prints its usage. When a run that `--run` names is not stored, it deletes nothing, also none of the other runs, and exits with 1. The message names each missing run, e.g., "There is no stored run 9."

```
chd prune --run 1 --run 4
chd prune --before 2026-10-01 --yes
```

It lists the runs it will delete and asks you to type y first. `--yes` skips the question. When there is no input to read the answer from, e.g., in a scheduled job, it deletes nothing and exits with 1, so add `--yes` there. A run that is still marked "running" is kept unless you add `--force`. Reports that are already written stay in the reports folder. See [How runs are stored](runs.md#deleting-runs).

## export and import

`export` writes every stored run to a folder, as one Parquet file for each table and a `manifest.json` file. Parquet is a file format for tables that DuckDB, Python and most data tools read. The folder must be new or empty.

```
chd export --out backup/2026-11
```

`import` copies the runs of another chd database, or of a folder that `export` wrote, into the database that `--db` names. It makes that database when it does not exist.

```
chd import data/chd-old.duckdb
chd import backup/2026-11 --db data/other.duckdb
```

- A run that the database already holds is left out, so you can import the same source again. A run counts as held when its data view, segment, run date and start time match. The whole run is left out, also a pair that `chd individual` added to it in the source after the first import. Add that pair again with `chd individual` in the database you imported into.
- The runs keep their numbers when those numbers are free. If one is taken, each imported run gets the next free number, and the command lists the changes.
- If any part fails, nothing is imported.
- Neither command changes the source, and neither calls Adobe.

`export` also reads a file that this version of the tool refuses because of its layout. `import` is how you keep your runs when a new version changes the layout. See [How runs are stored](runs.md#layout-versions).

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Everything worked. `alerts` printed at least one alert. |
| 1 | The command failed. The message on stderr says why. `config` exits with 1 when it finds no whole credential, and prints why on stdout. `run` also exits with 1 when the run ends "failed". `prune` also exits with 1 when you answer no, or when a run that `--run` names is not stored. `alerts` also exits with 1 when a data view has no finished run. |
| 2 | An option is wrong, e.g., `--change-alert 12`, or two options do not go together, e.g., `--profile` with `--config`. The command prints its usage. `check` also exits with 2 when `--data-view` matches nothing that the credential can see, or matches more than one data view. |
| 3 | `run` or `individual` finished, but some columns or requests had problems. The report's status section lists them. After a run of several data views, at least one data view ended "partial" and none failed. |
| 4 | `alerts` found no alerts in the chosen runs. See [Exit codes of alerts](#exit-codes-of-alerts). |
| 5 | `check` found limited access, or a check could not be run. |
| 130 | You stopped the command with Ctrl-C. A run that `chd run` had started is marked "failed". A pair that `chd individual` was adding is removed. |
| 141 | The program that reads the output closed it before the command finished, e.g., `head` in `chd alerts --data-view my_data_view \| head -1`. The command stops without a message. This holds on Windows too, also for a large output, e.g., `chd alerts --format json`. A command that had already failed, was stopped or chose another code keeps its own code, e.g., 1, 3 or 130, and its message stays on stderr. Only the output counts. When the program that reads stderr closes it, e.g., in `chd alerts --data-view my_data_view 2>&1 >alerts.txt \| head -1`, the command does not exit with 141, and the lines that it wrote to `alerts.txt` stay there. |

## Defaults

| Setting | Default |
|---|---|
| Database | `./data/chd.duckdb`, or `~/.cja/orgs/<name>/chd.duckdb` with a profile |
| Report folder | `./reports/` |
| Individual Component Summary pair | The page name field by Occurrences, else a dimension named Page or Page Name, else the first dimension by name that is not a time dimension. See `--dimension` above. |
| Large drop slider, and the large drop of `alerts` | 30 percent |
| Large spike slider, and the large spike of `alerts` | 50 percent |
| Anomaly method | `CHD_ANOMALY_METHOD` when it is set, else `adobe`, Adobe's anomaly detection |
| Anomaly sensitivity | `CHD_ANOMALY_SENSITIVITY` when it is set, else `normal` |
| Columns per trend request | 20 |
| Requests at the same time | 8 |
