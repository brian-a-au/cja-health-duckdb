# Email alerts

[README](../README.md) · [Usage](usage.md) · [Configuration](configuration.md) · [The report](report.md) · [How runs are stored](runs.md) · [DuckDB guide](duckdb.md) · [Run it every day](scheduling.md) · **Email alerts** · [Slack alerts](slack-alerts.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)

The example script [`examples/send_alerts.py`](examples/send_alerts.py) emails the latest alerts for one or more data views, with an HTML table and a plain text part. The email has one section for each data view that has alerts. It sends nothing when no data view has alerts. That way an empty inbox means healthy data views. To post the alerts to a Slack channel instead, see [Slack alerts](slack-alerts.md).

## Step by step

These steps take you from nothing to a first email. The commands use the profile `prod` and the data view ID `my_data_view`. Put your own profile and data view ID in their place. The sections after this one explain each part in more detail.

1. **Install the tool and download the script.** You do not need a clone of this repository. Install `chd` from PyPI, and download the one script file into a folder of your choice, e.g., `~/chd`. The link holds a version, `v0.1.0`, so you get the script of that release:

   ```
   uv tool install cja-health-duckdb
   curl -fLO https://raw.githubusercontent.com/brian-a-au/cja-health-duckdb/v0.1.0/docs/examples/send_alerts.py
   ```

   In Windows PowerShell, download it with `Invoke-WebRequest https://raw.githubusercontent.com/brian-a-au/cja-health-duckdb/v0.1.0/docs/examples/send_alerts.py -OutFile send_alerts.py`. You can also open the link in a browser and save the page as `send_alerts.py`.

   If you installed `chd` before, update it with `uv tool upgrade cja-health-duckdb`. If the terminal then says it cannot find `chd`, run `uv tool update-shell` and open a new terminal. With pipx, install the tool with `pipx install cja-health-duckdb`, and run the script with `python3 send_alerts.py` in place of `uv run python send_alerts.py`.

   When you install a newer `chd`, download the script again with the new version in the link, e.g., `v0.1.1`. `uv tool list` shows the version you have. The script and the tool then come from the same release.

   Run every command below in the folder that holds the script. To work from a clone instead, see [Run it](#run-it).

2. **Check the data view once.** The script emails the alerts of runs that are already in the database, so make a run first:

   ```
   chd run --profile prod --data-view my_data_view
   ```

   With a profile, the database is `~/.cja/orgs/prod/chd.duckdb`. Without a profile, it is `./data/chd.duckdb`.

3. **Find the data view ID.** The script takes IDs, not names. List the stored runs and copy the ID from the data view column:

   ```
   chd runs --profile prod
   ```

   The script uses the latest run of the data view that has the status "ok" or "partial". A run that failed does not count.

4. **Write the email to a file.** Run the script without any mail settings:

   ```
   uv run python send_alerts.py ~/.cja/orgs/prod/chd.duckdb my_data_view
   ```

   It prints "Wrote alerts.eml with 13 alerts. Set SMTP_HOST to send it." and writes `alerts.eml` in the current folder. When it prints "No alerts for my_data_view." and "Nothing to send.", the latest run of the data view has no alerts. The script then writes no file and exits with 2. This line prints "?" in place of each character of the data view ID that could change the terminal, as `chd` does. Use `--all` in place of `my_data_view` to include every data view in the file.

5. **Open `alerts.eml`.** Double click it, or open it with your mail program, e.g., Apple Mail, Outlook or Thunderbird. Check that the table and the counts look right.

6. **Get the settings of your mail server.** You need these from your mail provider or your IT team:

   - The host name of the outgoing mail server, e.g., `smtp.example.com`.
   - The port. The script uses 587 unless you set another one. The server must accept STARTTLS on that port. Port 465 does not work.
   - The user name and password, when the server needs a login. Some providers want an app password here in place of your normal password, e.g., Gmail.
   - The address the email comes from, and the address it goes to. To send to several people, separate their addresses with commas in `MAIL_TO`.

7. **Set the mail settings.** On macOS or Linux:

   ```sh
   export SMTP_HOST='smtp.example.com'
   export SMTP_PORT='587'
   export SMTP_USER='alerts@example.com'
   export SMTP_PASSWORD='your password'
   export MAIL_FROM='alerts@example.com'
   export MAIL_TO='team@example.com'
   ```

   On Windows, in the Command Prompt, use `set` in place of `export` and put the quotes around the name, the `=` and the value, e.g., `set "SMTP_PASSWORD=your password"`. Then a character such as `&` or `^` in the password stays part of it. In a `.cmd` file, write each `%` of a value as `%%`. See [Windows](scheduling.md#windows). In PowerShell, write `$env:SMTP_HOST = 'smtp.example.com'`. Leave out `SMTP_USER` and `SMTP_PASSWORD` when the server needs no login. The settings last until you close the terminal.

8. **Check the mail settings.** Send a test message:

   ```
   uv run python send_alerts.py --test
   ```

   It prints "Sent a test message to team@example.com." Check that it reached the inbox. It reads no alerts and needs no database. When a setting is missing, it names it, e.g., "--test needs SMTP_HOST, MAIL_FROM and MAIL_TO. Set MAIL_TO." When the server does not take the message, it prints one line that says why.

9. **Send the email.** Run the same command as in step 4:

   ```
   uv run python send_alerts.py ~/.cja/orgs/prod/chd.duckdb my_data_view
   ```

   It prints "Sent 13 alerts to team@example.com." When it cannot send, it prints one line that says why and sends nothing, e.g., "The mail server refused the login. Check SMTP_USER and SMTP_PASSWORD. Nothing was sent to smtp.example.com." Fix the setting and run it again.

10. **Run it every day.** To run the check and the email each morning, follow [Run it every day](scheduling.md). The scheduled script holds the same mail settings.

## What the email holds

Each section lists the alerts that are new on the day first, and its heading counts them, e.g., "Web Store (dv_webstore), 2026-11-11: 13 alerts, 1 new". Each alert says since when it has held, e.g., "since 2026-11-09, 3 days".

When a data view has a [data-view-wide event](duckdb.md#data_view_eventsrun-), its section starts with one line for the event, e.g., "Data-view-wide event: 356 of the 356 components that collected data had a value of 0 on 2026-11-11". A table of the first 5 alerts of the event follows, and a line counts the others. Then "Other alerts" lists the alerts outside the event. So when the data of a whole data view stops, the email has 5 rows for it, not 356. The subject still counts every alert.

When most components of one dataset alerted, the section has one line for the [dataset event](duckdb.md#dataset_eventsrun-) after the data-view-wide events, e.g., "Dataset event: 12 of the 20 components of Web events (event dataset) that collected data and can raise alerts had an alert on 2026-11-11". The alerts of the dataset stay in the tables. A chd version without dataset events gives no such line.

### When the latest run is old

A run is old when its alerts are for a day before yesterday in the time zone of the data view, e.g., because the runs after it failed or the daily job stopped. Its section then starts with a warning, e.g., "Warning: The latest finished run of my_data_view has the alerts of 2026-11-13, but yesterday was 2026-11-16 in the time zone of the data view. 2 later runs of it failed." The section is sent also when the data view has no alerts, and the subject then says "CJA Health warning for my_data_view". The script exits with 1 after it sent the email.

## Run it

The script gets its alerts from `chd alerts --format json`, and builds and sends the email itself. So it needs `chd`. You can run the script in two ways:

- Download only the script and install `chd` from PyPI, as in [Step by step](#step-by-step). The script then uses the `chd` program that `uv tool install` put on your `PATH`. To run it without installing `chd`, add it to the command, e.g., `uv run --with cja-health-duckdb python send_alerts.py ...`.
- Run it from a clone of this repository, where `uv run` already has `chd`. The commands below are for a clone.

The script looks for `chd` in the Python that runs it first, then for the `chd` program on your `PATH`. Without either, it stops with exit code 1 and says how to install it. When the `chd` it finds is another program of that name, it stops with exit code 1 and says how to install cja-health-duckdb.

```
uv run python docs/examples/send_alerts.py ~/.cja/orgs/prod/chd.duckdb my_data_view
uv run python docs/examples/send_alerts.py ~/.cja/orgs/prod/chd.duckdb my_data_view other_data_view
uv run python docs/examples/send_alerts.py ~/.cja/orgs/prod/chd.duckdb --all
```

## Options

It reads the latest run of each data view without a segment, from `latest_runs`. `--all` uses every data view that has such a run in the file. Add `--segment ID` for the latest runs with that segment. The subject and the heading of each section then name the segment, e.g., "Web Store (my_data_view), segment s300_x, 2026-11-16: 3 alerts". The script takes only data view IDs and segment IDs, not names, and they must match exactly. `--threshold` sets the large drop percent as a share, e.g., `--threshold 0.20` for 20 percent. The default is `0.30`. `--spike-threshold` sets the large spike percent the same way, up to `2`. The default is `0.50`. The script gives each share to `chd alerts` as the exact percent, e.g., `0.275` as `--change-alert 27.5`. It does not round the percent.

`--anomaly-method` chooses the anomaly method that flags the unusual values, and `--anomaly-sensitivity` sets how wide the range of a local method is. The script gives both to `chd alerts`, so they take the same values as on `chd run`, and the defaults are the same, `adobe` and `normal`. So by default the script uses Adobe's flags. With `adobe`, `low` or `high` stops the script with exit code 1 and the message of `chd`, because Adobe returns its own range. The email says which method flagged the unusual values, and it names the sensitivity when it is not `normal`, e.g., "The Weekday median method with high sensitivity flagged the unusual values."

Without these two options, `chd alerts` reads the variables `CHD_ANOMALY_METHOD` and `CHD_ANOMALY_SENSITIVITY`, as `chd run` does. Set them once for a scheduled job, and the reports and the email use the same method. An option wins over its variable, and an empty variable counts as not set. A value that is not a method or a sensitivity stops the script with exit code 1, and the message names the variable. See [Set the anomaly method once](usage.md#set-the-anomaly-method-once).

`chd alerts` uses the rules of the installed `chd`, also on a file that an older version wrote, so every method and sensitivity works on any file.

`--new-only` lists only the alerts that are new on the day, e.g., a large drop that started yesterday, and leaves out the alerts that have held for longer. The subject then says "new", e.g., "2 new CJA Health alerts for my_data_view on 2026-11-16". A data-view-wide event keeps its line also when none of its alerts is new, so a data view whose data stopped days ago is still named every day. When the email holds only such events, the subject says so, e.g., "CJA Health: a data-view-wide event goes on in my_data_view".

`--always` sends a short message when there are no alerts, e.g., with the subject "No CJA Health alerts for 3 data views". Then an empty inbox no longer means healthy data views. It means that the daily job did not run, so you notice a job that stopped. Without `--always`, the script sends nothing on a day without alerts.

When a data view ID that you gave has no finished run, the email names it, e.g., "There is no finished run of my_data_view in the database.", and is a warning, not an all-clear. The script sends this warning also when no data view has alerts, and also without `--always`. It then exits with 1. With `--segment`, the line names the segment, e.g., "There is no finished run of my_data_view with the segment s300_x in the database."

`--test` sends a test message to check the mail settings, see step 8 of [Step by step](#step-by-step). It needs `SMTP_HOST`, `MAIL_FROM` and `MAIL_TO`, and writes no `alerts.eml`. It does not read the database and does not need `chd`, so you can give it alone.

## Send it

Without `SMTP_HOST`, it writes `alerts.eml` in the current folder, which you can open and check first. Without `MAIL_FROM` and `MAIL_TO`, the file comes from `chd@localhost` and goes to `you@example.com`. To send, set `SMTP_HOST`, `MAIL_FROM` and `MAIL_TO`. When `SMTP_HOST` is set and `MAIL_FROM` or `MAIL_TO` is not, the script sends nothing and exits with 1. It prints one line that names the missing settings, e.g., "Sending needs MAIL_FROM and MAIL_TO when SMTP_HOST is set. Set MAIL_TO. Nothing was sent." Set `SMTP_PORT` when the server does not use 587. Set `SMTP_USER` and `SMTP_PASSWORD` when the server needs a login. The script connects without encryption and then turns it on with the STARTTLS command. It does not work with a server that needs encryption from the start, e.g., on port 465.

The script checks the certificate of the server and that it was made for the name in `SMTP_HOST`. It waits at most 60 seconds for an answer from the server. When it cannot send, e.g., the server refuses the login or `SMTP_PORT` is not a number, it prints one line that says why and exits with 1. The line never holds the password. The mail login takes only ASCII characters, which are the English letters without accents, the digits and the usual signs. So `SMTP_USER` and `SMTP_PASSWORD` must not hold a letter such as `ä`. See [Troubleshooting](troubleshooting.md#email-and-slack-alerts) for each line.

## Exit codes

It exits with these codes:

- 0 when it sent or wrote a message
- 1 when something is wrong, e.g., the file holds no finished run of a data view, or the latest finished run of a data view is old. The alerts of the other data views and the warnings are still sent. A wrong option also exits with 1 and prints the usage. So does an email that the script could not send.
- 2 when there was nothing to send. With `--always`, the script sends the all-clear message and exits with 0 instead.

To run the check and the email every morning on Windows, macOS or Linux, see [Run it every day](scheduling.md). The [DuckDB guide](duckdb.md#email-recipes) has SQL recipes for your own emails, e.g., only the alerts that are new, or each alert to the owner of its component.
