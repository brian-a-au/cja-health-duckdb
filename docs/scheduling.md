# Run it every day

[README](../README.md) · [Usage](usage.md) · [Configuration](configuration.md) · [The report](report.md) · [How runs are stored](runs.md) · [DuckDB guide](duckdb.md) · **Run it every day** · [Email alerts](email-alerts.md) · [Slack alerts](slack-alerts.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)

This page shows how to check every data view each morning and get one email with the alerts. The schedule runs two commands:

1. `chd run --all-data-views` checks every data view the credential can see. It stores one run and writes one report for each data view.
2. [`docs/examples/send_alerts.py`](examples/send_alerts.py) emails the alerts of the latest runs. It gets them from `chd alerts`. It sends nothing when no data view has alerts.

These steps use `chd` from PyPI and the email script on its own, without a clone of this repository. They keep everything in one folder, `~/chd`, or `%USERPROFILE%\chd` on Windows. The folder holds the email script, the daily job and the reports. Step 1 of [Email alerts](email-alerts.md#step-by-step) shows how to install `chd` and download the script. Download it into this folder. The script runs `chd`, so a job that runs it on a computer without `chd` stops with exit code 1 and a message that says how to install it.

## Before you start

- **Use a profile.** With `--profile prod`, the tool reads the credential from `~/.cja/orgs/prod/config.json` and keeps the database in `~/.cja/orgs/prod/chd.duckdb`. Both paths stay the same, whatever folder the schedule starts in. See [Configuration](configuration.md#profiles).
- **Run both commands once by hand** in the `chd` folder. Fix any problem before you schedule them.

  ```
  chd run --profile prod --all-data-views
  uv run python send_alerts.py ~/.cja/orgs/prod/chd.duckdb --all
  ```

- **Check the email first.** Without `SMTP_HOST`, the script writes `alerts.eml` in the current folder. Open it, and set the mail settings when it looks right. See [Email alerts](email-alerts.md). To post the alerts to a Slack channel instead, download [`send_slack.py`](slack-alerts.md) into the folder and use it in place of the email script. It takes the same arguments. Set `SLACK_WEBHOOK_URL` in place of the mail settings.
- **Choose the anomaly method once for the job.** The scripts below set the variables `CHD_ANOMALY_METHOD` and `CHD_ANOMALY_SENSITIVITY`. `chd run` reads them, and so does `chd alerts`, which `send_alerts.py` runs. So the reports and the email always flag the same values. The scripts set the defaults, `adobe` and `normal`, which use Adobe's anomaly detection. To use a local method, change the two values, e.g., to `weekday-median` and `high`. Do not also give `--anomaly-method` or `--anomaly-sensitivity` to only one of the commands, because an option wins over the variable. See [Set the anomaly method once](usage.md#set-the-anomaly-method-once) and [The report](report.md#anomaly-detection-methods).
- **Keep the reports where you want them.** Reports go to `./reports/` in the folder the schedule starts in, which is the `chd` folder below. To choose another folder, add `--out`, e.g., `--out ~/chd-reports`.

The script with the commands holds your mail password when your server needs a login. Only your user account should be able to read it. The steps below show how.

## What happens when a data view fails

`chd run` checks the other data views when one fails. Its exit code is then 1. The schedule below sends the email anyway, so the alerts of the other data views still reach you. The run's output, which the schedule keeps in a log file, names the data view that failed.

The email uses the latest run of each data view that ended "ok" or "partial". For a data view whose run failed today, that is an older run. Each section of the email gives the date of its alerts, so you can see this.

## Know when the job stops

The email script sends nothing on a day without alerts. A day without an email then means one of two things: the data views are healthy, or the job did not run. To tell the two apart, add `--always` to the command of the script, e.g.:

```
uv run python send_alerts.py "$HOME/.cja/orgs/prod/chd.duckdb" --all --always
```

The script then sends a short message, e.g., "No CJA Health alerts for 3 data views", on a day without alerts. A day without any email means that the job did not run. `send_slack.py` takes `--always` too.

When the run of a data view fails, or no run was made, the latest finished run of the data view is old. The email then has a warning for the data view, also without `--always` and without alerts, e.g., "The latest finished run of my_data_view has the alerts of 2026-11-13, but yesterday was 2026-11-16 in the time zone of the data view. 2 later runs of it failed." The script exits with 1 after it sent the email. See [Troubleshooting](troubleshooting.md#email-and-slack-alerts).

Before you schedule the job, check the mail settings with `uv run python send_alerts.py --test`, or the webhook with `uv run python send_slack.py --test`.

## Without the email script

`chd alerts` prints the alerts as plain text, and exits with 4 when there are none. So a job that has its own way to send mail can run it after `chd run`, e.g., with a `mail` program:

```sh
chd alerts --profile prod --all-data-views > alerts.txt && mail -s "CJA Health alerts" team@example.com < alerts.txt
```

The `&&` sends the mail only when the command exits with 0, which means that it printed at least one alert. See [Exit codes of alerts](usage.md#exit-codes-of-alerts). The steps below use the email script, which sends one HTML email.

## macOS and Linux

Save the commands in a script in the `chd` folder, e.g., `~/chd/daily.sh`. Change the paths and the mail settings to yours:

```sh
#!/bin/sh
cd "$HOME/chd" || exit 1
export PATH="$HOME/.local/bin:$PATH"
export SMTP_HOST=smtp.example.com
export MAIL_FROM=chd@example.com
export MAIL_TO=team@example.com
export SMTP_USER=chd@example.com
export SMTP_PASSWORD='your mail password'
export CHD_ANOMALY_METHOD=adobe
export CHD_ANOMALY_SENSITIVITY=normal
chd run --profile prod --all-data-views
uv run python send_alerts.py "$HOME/.cja/orgs/prod/chd.duckdb" --all
```

- A scheduled job does not read your shell settings, so it may not find `chd` or `uv` by name. The `export PATH` line adds `~/.local/bin`, where `uv tool install` puts `chd` and where the uv installer puts `uv`. The email script also needs it, because it runs the `chd` program it finds there. Run `command -v chd` and `command -v uv` to see where they are on your computer. If one is in another folder, e.g., `/opt/homebrew/bin` on a Mac with Homebrew, add that folder to the line, e.g., `export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"`.
- Make the script readable only by you: `chmod 700 ~/chd/daily.sh`.
- From a clone of this repository, start the script with `cd` to the clone, put `uv run` in front of `chd`, and use `docs/examples/send_alerts.py` as the path of the email script.

### With cron

Run `crontab -e` and add this line. It starts the script at 7:30 every morning and adds its output to a log file:

```
30 7 * * * /bin/sh "$HOME/chd/daily.sh" >> "$HOME/chd-daily.log" 2>&1
```

cron does not run a job while the computer sleeps or is off. On a Mac, use launchd instead, as shown next.

### With launchd on a Mac

launchd runs a job that it missed when the Mac was asleep, as soon as the Mac wakes. It does not run a job that it missed when the Mac was off. That job waits for the next 7:30. Save this file as `~/Library/LaunchAgents/local.chd.daily.plist`. Change `you` to your user name:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>local.chd.daily</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>/Users/you/chd/daily.sh</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>7</integer>
    <key>Minute</key>
    <integer>30</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>/Users/you/chd-daily.log</string>
  <key>StandardErrorPath</key>
  <string>/Users/you/chd-daily.log</string>
</dict>
</plist>
```

Then load it:

```
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.chd.daily.plist
```

To start it once now and check the log, run `launchctl kickstart gui/$(id -u)/local.chd.daily`. To remove the job, run `launchctl bootout gui/$(id -u)/local.chd.daily`.

## Windows

Save the commands in a file in the `chd` folder, e.g., `C:\Users\you\chd\daily.cmd`. Change the paths and the mail settings to yours:

```bat
@echo off
cd /d "%USERPROFILE%\chd" || exit /b 1
set PATH=%USERPROFILE%\.local\bin;%PATH%
set "SMTP_HOST=smtp.example.com"
set "MAIL_FROM=chd@example.com"
set "MAIL_TO=team@example.com"
set "SMTP_USER=chd@example.com"
set "SMTP_PASSWORD=your mail password"
set "CHD_ANOMALY_METHOD=adobe"
set "CHD_ANOMALY_SENSITIVITY=normal"
(
  chd run --profile prod --all-data-views
  uv run python send_alerts.py "%USERPROFILE%\.aa\orgs\prod\chd.duckdb" --all
) >> "%USERPROFILE%\chd-daily.log" 2>&1
```

- A scheduled task may not find `chd` or `uv` by name. The `set PATH` line adds `%USERPROFILE%\.local\bin`, where `uv tool install` puts `chd.exe` and where the uv installer puts `uv.exe` by default. The email script also needs it, because it runs the `chd` program it finds there. Run `where chd` and `where uv` in Command Prompt to see where they are on your computer. If one is in another folder, add that folder to the line.
- Keep the quotes around the name, the `=` and the value of each `set` line. Without them, a character such as `&`, `|`, `<`, `>` or `^` in the password ends the line or changes it. The Command Prompt also reads a `%` in a `.cmd` file as the start of a variable, so write each `%` of a password as `%%`, e.g., `set "SMTP_PASSWORD=50%%off"` for the password `50%off`.
- From a clone of this repository, use `cd` to the clone, put `uv run` in front of `chd`, and use `docs\examples\send_alerts.py` as the path of the email script.
- The file is in your user folder. By default, other users of the computer cannot read it, except administrators.
- The part in brackets adds the output of both commands to `chd-daily.log` in your user folder.

Open Command Prompt and create a task that starts the file at 7:30 every morning:

```
schtasks /Create /TN "chd daily" /SC DAILY /ST 07:30 /TR "%USERPROFILE%\chd\daily.cmd"
```

- The task runs only while you are signed in to Windows. To run it when you are not signed in, open Task Scheduler, open the task, and choose "Run whether user is logged on or not".
- If the path has a space in it, put it in quotes inside the quotes, e.g., `/TR "\"C:\My Files\daily.cmd\""`.
- To start it once now and check the log, run `schtasks /Run /TN "chd daily"`. To remove it, run `schtasks /Delete /TN "chd daily"`.

## Check that it works

- Read the log file after the first scheduled run. Each data view has a line such as "Run 12 for my_data_view finished with status: ok". The last line from `chd run` counts the data views that ended "ok", "partial" and "failed". The lines from `send_alerts.py` come after it. When the credential sees only one data view, `chd run` does not print the count line.
- When the email could not be sent, the log has one line from `send_alerts.py` that says why, e.g., "The mail server refused the login. Check SMTP_USER and SMTP_PASSWORD." Fix the mail settings in the script and start the task once by hand.
- Run `chd runs --profile prod` to list the stored runs.
- The database grows by one run for each data view each day. To delete old runs, see [Deleting runs](runs.md#deleting-runs). In a schedule, add `--yes` to `chd prune`, because there is no input to read the answer from.
