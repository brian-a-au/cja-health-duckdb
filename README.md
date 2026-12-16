# cja-health-duckdb

[![Tests](https://github.com/brian-a-au/cja-health-duckdb/actions/workflows/tests.yml/badge.svg)](https://github.com/brian-a-au/cja-health-duckdb/actions/workflows/tests.yml)
[![Lint](https://github.com/brian-a-au/cja-health-duckdb/actions/workflows/lint.yml/badge.svg)](https://github.com/brian-a-au/cja-health-duckdb/actions/workflows/lint.yml)
[![PyPI](https://img.shields.io/pypi/v/cja-health-duckdb.svg)](https://pypi.org/project/cja-health-duckdb/)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![Coverage](https://img.shields.io/badge/coverage-95%25-brightgreen.svg)](https://github.com/brian-a-au/cja-health-duckdb/tree/main/tests)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![DuckDB 2.0](https://img.shields.io/badge/DuckDB-2.0-fff000.svg)](https://duckdb.org/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://github.com/brian-a-au/cja-health-duckdb/blob/main/LICENSE)

cja-health-duckdb checks the health of a Customer Journey Analytics data view. For every dimension and metric of the data view, it shows yesterday's value, its weekday average, and whether Adobe's anomaly detection flagged it. The weekday average is the average of the same weekday in the 12 weeks before, e.g., the 12 Mondays before a Monday. It also finds large drops and large spikes against the weekday average. It finds values that dropped to zero, and it lists components that never collected data apart.

It reads the [Customer Journey Analytics API](https://developer.adobe.com/cja-apis/docs/) and only reads. The command is `chd`. It is the sibling of [aa-health-duckdb](https://github.com/brian-a-au/aa-health-duckdb), which does the same for an Adobe Analytics report suite.

[![Slideshow of the report: summary tiles, a calendar of alerts by day, trend charts with expected ranges, the events of each dataset, component tables, alerts, and light and dark mode](https://raw.githubusercontent.com/brian-a-au/cja-health-duckdb/main/docs/showcase.gif)](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/showcase.png)

## What it does

- **One report you can open anywhere.** Each run writes one HTML file that works in any browser, offline. It has three tabs: Components Summary, Individual Component Summary and Alerts Summary. [The report](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/report.md) walks through it.
- **Alerts that matter.** It lists Adobe's anomaly flags, drops and spikes larger than percents you set with two sliders, and components that dropped to zero. Components that never collected data are listed apart, so they don't hide real problems. In place of Adobe's flags, it can use one of three simpler methods that it computes from the run's own data. You choose one with `--anomaly-method`. See [Anomaly detection methods](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/report.md#anomaly-detection-methods).
- **Every run kept.** It stores each run in a local DuckDB file, so you can compare runs, data views and organizations with SQL, and send alert emails only when something is new. See the [DuckDB guide](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/duckdb.md). `chd alerts` prints the alerts of stored runs as text, JSON or CSV, e.g., for a daily email. See [Usage](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/usage.md#alerts).
- **Any dimension by any metric.** The Individual Component Summary shows the top 100 values and the daily trend of one dimension by one metric. It can hold several such pairs, and you add one in a few seconds.
- **Plain errors.** When sign-in or access fails, it names the cause and the fix.
- **Read-only and private.** It only reads from Adobe, never shows or stores your credential, and never sends usage data.

## Quick start

You need:

- Python 3.12 or newer, and [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/) to install the tool
- an [OAuth Server-to-Server credential](https://developer.adobe.com/developer-console/docs/guides/authentication/ServerToServerAuthentication/) with the Customer Journey Analytics API and the Adobe Experience Platform API, made in the [Adobe Developer Console](https://developer.adobe.com/console/)
- the credential's technical account in a CJA product profile, in the [Adobe Admin Console](https://adminconsole.adobe.com/)

[Configuration](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/configuration.md#create-the-credential) walks through both steps.

1. Install the tool from [PyPI](https://pypi.org/project/cja-health-duckdb/). It adds the `chd` command:

   ```
   uv tool install cja-health-duckdb
   ```

   With pipx, run `pipx install cja-health-duckdb` instead. To work from a clone of this repository, see [Development](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/development.md#work-from-a-clone), and put `uv run` in front of each command, e.g., `uv run chd check`.

2. Save the credential's four values in `config.json` in the folder where you run `chd`, or use a profile. See [Configuration](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/configuration.md).

   ```json
   {
     "org_id": "YOUR_ORG_ID@AdobeOrg",
     "client_id": "YOUR_CLIENT_ID",
     "secret": "YOUR_CLIENT_SECRET",
     "scopes": "openid, AdobeID, additional_info.projectedProductContext"
   }
   ```

3. Check the sign-in and find your data view:

   ```
   chd check
   chd dataviews
   chd check --data-view "My Data View"
   ```

   `--data-view` takes a data view ID or a name. [How IDs and names are matched](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/usage.md#how-ids-and-names-are-matched) gives the rules.

4. Fetch the data and write the report. It prints the report's path at the end:

   ```
   chd run --data-view "My Data View"
   ```

   To check several data views, give `--data-view` more than once, or use `--all-data-views` for every data view.

5. Open the HTML file in your browser.

If something fails, see [Troubleshooting](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/troubleshooting.md).

## Documentation

| Document | What it covers |
|---|---|
| [Usage](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/usage.md) | Every command, with its options, exit codes and defaults |
| [Configuration](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/configuration.md) | Where the tool finds your credential, profiles, and the Admin Console permissions it needs |
| [The report](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/report.md) | A walkthrough of the HTML report: the sliders, tiles, tabs, alerts and copying, and the anomaly detection methods |
| [How runs are stored](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/runs.md) | The DuckDB file, run numbers, deleting runs, keeping runs when the layout changes, and the tables inside |
| [Run it every day](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/scheduling.md) | A daily check of every data view with an alert email, on Windows, macOS and Linux |
| [Email alerts](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/email-alerts.md) | An example script that emails the alerts each morning, and only when there are any |
| [Slack alerts](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/slack-alerts.md) | An example script that posts the alerts to a Slack channel, with a table for each data view |
| [DuckDB guide](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/duckdb.md) | SQL recipes: alert emails, owner routing, digests across data views and organizations, audits and exports |
| [Troubleshooting](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/troubleshooting.md) | Sign-in problems, limited access, warnings and database errors |
| [Development](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/development.md) | Working from a clone, tests, lint and releases. See also [AGENTS.md](https://github.com/brian-a-au/cja-health-duckdb/blob/main/AGENTS.md) |

## Related tools

These read-only tools use the same kind of credential as `chd`.

- [aa-health-duckdb](https://github.com/brian-a-au/aa-health-duckdb) checks the health of an Adobe Analytics report suite. `chd` started as a copy of it.
- [cja_auto_sdr](https://github.com/brian-a-au/cja_auto_sdr) builds a Solution Design Reference for Customer Journey Analytics data views. It shares its profiles in `~/.cja/orgs/` with `chd`, so one credential can serve both. See [Share one credential across tools](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/configuration.md#share-one-credential-across-tools).
- [sdr-grader](https://github.com/brian-a-au/sdr-grader) checks an implementation against a set of rules, and writes an HTML report card with a grade.
- [sdr-visualizer](https://github.com/brian-a-au/sdr-visualizer) writes one HTML file with a searchable catalog of the components, and a graph of which components refer to which.

sdr-grader and sdr-visualizer read the JSON files that cja_auto_sdr writes. They do not call Adobe themselves.

## Known limits

- Each run and each report covers one data view. `chd run` can check several data views in one command, but it checks them one after another and writes one report for each.
- On some data views, Adobe refuses the segment that counts a dimension. A run then checks the metrics and the events of each dataset, but no dimension. `chd check --data-view` shows whether the segment is allowed. See [Troubleshooting](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/troubleshooting.md).
- It is in English only.
- The `chd` command does not send email. The [DuckDB guide](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/duckdb.md#email-recipes) shows how to send alerts with a short script.
- The tool starts no more than 12 requests in any 6 seconds. Two `chd` commands that run at the same time with the same credential each keep their own count, so together they can send more. After a rate limit or a temporary error, the tool waits and tries again. See [Troubleshooting](https://github.com/brian-a-au/cja-health-duckdb/blob/main/docs/troubleshooting.md#problems-in-the-status-section).

## Community

Contributions are welcome within the project's intentionally narrow scope. Read [CONTRIBUTING.md](https://github.com/brian-a-au/cja-health-duckdb/blob/main/CONTRIBUTING.md) before you open a pull request. Report security issues privately as described in [SECURITY.md](https://github.com/brian-a-au/cja-health-duckdb/blob/main/SECURITY.md). Do not put a vulnerability, a credential or data from Adobe in a public issue. Participation is governed by the [Code of Conduct](https://github.com/brian-a-au/cja-health-duckdb/blob/main/CODE_OF_CONDUCT.md).

## License

Apache License 2.0. See [LICENSE](https://github.com/brian-a-au/cja-health-duckdb/blob/main/LICENSE).

This is an unofficial tool. Adobe does not make, support or endorse it. Adobe and Customer Journey Analytics are names that belong to Adobe.
