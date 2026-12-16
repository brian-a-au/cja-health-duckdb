# Configuration

[README](../README.md) · [Usage](usage.md) · **Configuration** · [The report](report.md) · [How runs are stored](runs.md) · [DuckDB guide](duckdb.md) · [Run it every day](scheduling.md) · [Email alerts](email-alerts.md) · [Slack alerts](slack-alerts.md) · [Troubleshooting](troubleshooting.md) · [Development](development.md)

The tool signs in to Adobe with an [OAuth Server-to-Server credential](https://developer.adobe.com/developer-console/docs/guides/authentication/ServerToServerAuthentication/), which you create in the [Adobe Developer Console](https://developer.adobe.com/console/). This page explains how to create it, where the tool looks for it, and which permissions it needs.

## Create the credential

You need permission to create projects in the Adobe Developer Console. If you don't have it, ask a System Administrator of your Adobe organization.

1. Open the [Adobe Developer Console](https://developer.adobe.com/console/) and create a new project, or open an existing one.
2. Click **Add API**, choose **Customer Journey Analytics**, and choose **OAuth Server-to-Server** as the authentication type. Add the **Adobe Experience Platform** API to the same credential too, because Adobe asks for it for the Customer Journey Analytics API.
3. Open the new credential. Copy the **Client ID**, the **Client Secret**, the **Organization ID** and the **Scopes**.
4. Open the [Adobe Admin Console](https://adminconsole.adobe.com/). Under Customer Journey Analytics, open a product profile that holds the data views you want to check, and add the credential's technical account to it under **API credentials**. See [Permissions](#permissions) for what the product profile must include.
5. Save the four values as described below, then run `chd check`.

Adobe's guides explain each step in more depth:

- [OAuth Server-to-Server credentials](https://developer.adobe.com/developer-console/docs/guides/authentication/ServerToServerAuthentication/) in the Developer Console documentation
- [Customer Journey Analytics APIs](https://developer.adobe.com/cja-apis/docs/) on Adobe Developer

## The credential

The tool needs the four values of the credential:

```json
{
  "org_id": "YOUR_ORG_ID@AdobeOrg",
  "client_id": "YOUR_CLIENT_ID",
  "secret": "YOUR_CLIENT_SECRET",
  "scopes": "openid, AdobeID, additional_info.projectedProductContext"
}
```

Copy them from the credential's page in the Adobe Developer Console. The scopes must include `openid`, `AdobeID` and `additional_info.projectedProductContext`. Copy the full list from the console, e.g., with `read_organizations` too, rather than only these three.

## Where the tool looks

The tool uses the first of these sources that holds any of the four values:

1. **`--profile` or `--config`.** `--profile <name>` reads `~/.cja/orgs/<name>/config.json`. `--config <path>` reads the file at that path. The two options cannot be used together.
2. **The `CJA_PROFILE` variable.** It names a profile, as `--profile` does. `--config` wins over it.
3. **Environment variables.** Set `ORG_ID`, `CLIENT_ID`, `SECRET` and `SCOPES`. These are the names that the companion tools read. The tool also reads each name with `CHD_` in front, e.g., `CHD_SECRET`. You can mix the two forms, e.g., `CHD_SECRET` and `ORG_ID`. When both forms of one name are set with different values, the tool stops.
4. **A `.env` file.** Put a file named `.env` in the folder where you run the tool, with the four plain names, e.g., `SECRET=...`. The tool reads only these four lines of the file. A value may be in quotes, and a line may start with `export`. A `#` after a closing quote or after a space starts a comment. The tool reads each value as written, so `${NAME}` stays as it is. It does not read a `.env` file in a folder above, and it puts nothing from the file into the environment. So the file cannot set `CJA_PROFILE` or the `CHD_ANOMALY_` variables.
5. **`./config.json`.** A file named `config.json` in the folder where you run the tool.

The tool takes all four values from the one source that it uses. It never fills in a missing value from another source. A source that holds only some of the four values stops the command with the error `partial_source`, which names the missing values, e.g., `Missing credential keys in environment variables: SECRET (or CHD_SECRET)`. This is the order of the Adobe credentials standard, which the companion tools share.

Run `chd config` to see which source the tool uses, and which sources it did not use and why. It makes no call to Adobe. See [config](usage.md#config).

When you give `--config`, the tool uses no profile, also not for the database. So with `CJA_PROFILE` set, `chd run --config given.json` stores its runs in `./data/chd.duckdb` and not in the folder of the profile.

A `~` at the start of the `--config` path means your home folder, e.g., `--config "~/chd/config.json"`, also in quotes.

Two more variables, `CHD_ANOMALY_METHOD` and `CHD_ANOMALY_SENSITIVITY`, hold no credential. They set the defaults of `--anomaly-method` and `--anomaly-sensitivity`. See [Set the anomaly method once](usage.md#set-the-anomaly-method-once).

When the tool finds no credential at all, it stops and lists the ways to give one.

The tool reads a profile or config file as UTF-8 JSON. It accepts the byte-order mark that Windows PowerShell 5 adds. If the file is missing, is not valid JSON, or does not hold one JSON object, the tool stops and names the file.

### Notices and warnings

The tool prints no notice in this version. A later version may print a line that starts with "Notice" in the form `Notice [code]: message`, when a rule of the Adobe credentials standard would change which credential it uses. A notice never changes the result or the exit code of a command.

On macOS and Linux, the tool also prints one line that starts with "Warning (file_readable_by_others)" when other users of the computer can read a profile, a config file or a `.env` file that it read. Make the file private, e.g., with `chmod 600 config.json`. When the file is a link, the tool checks the file that the link points to. The tool does not check this on Windows.

### Errors that stop the lookup

When the tool cannot find a credential, it stops with one line on stderr in the form `Error [code]: message`, e.g., `Error [no_credential]: No credential was found. ...`. The form comes from the Adobe credentials standard. A program that runs `chd` and hides its stderr can find the line by its start and show it. The line never holds any part of the secret, and the tool prints it once per run. `chd config` reports the same problem on stdout and also prints the line on stderr. The exit code stays the same. Each error has a code:

| Code | What it means |
|---|---|
| `no_credential` | No source holds any of the four values. |
| `partial_source` | The source that the tool uses holds only some of the four values. It can be a profile, a config file, the environment variables or the `.env` file. |
| `variable_forms_differ` | A name is set with and without `CHD_` in front, e.g., `CHD_SECRET` and `SECRET`, with different values. |
| `profile_not_found` | The profile folder or its `config.json` file does not exist. |
| `file_unreadable` | The profile or the config file that the tool uses does not exist, cannot be read, is not valid JSON or does not hold one JSON object. It is also the code for a `.env` file that the tool cannot read or that is not valid UTF-8, when no source before it holds a value. |
| `invalid_profile_name` | The profile name is not valid. A name holds only letters, digits, dots, dashes and underscores, starts with a letter or a digit, and has 64 characters or fewer. |
| `profile_and_config_both_given` | A profile and `--config` were both given. With both options on the command line, the usage of the command follows the line. |

Other errors, e.g., a sign-in that Adobe refuses, still start with `Error:`. [Troubleshooting](troubleshooting.md#profiles-and-config-files) explains each message.

### Profiles

A profile is the same file that [cja_auto_sdr](https://github.com/brian-a-au/cja_auto_sdr) uses, so a profile you made with `cja_auto_sdr --profile-add` works in both tools, and one `CJA_PROFILE` setting picks the organization for both. The tool only reads profiles. Use cja_auto_sdr to create, test or change them, e.g., `cja_auto_sdr --profile-test prod`.

A profile also keeps its own database, `~/.cja/orgs/<name>/chd.duckdb`, so data from different organizations never shares a file. `--db` still wins over this. See [How runs are stored](runs.md).

## Share one credential across tools

[cja_auto_sdr](https://github.com/brian-a-au/cja_auto_sdr) keeps its profiles in the same folder, `~/.cja/orgs/<name>/config.json`, and reads the same four values. Create a profile once with `cja_auto_sdr --profile-add prod`, and both tools use it with `--profile prod` or `CJA_PROFILE=prod`. Run `chd check --profile prod` afterwards.

[aa-health-duckdb](https://github.com/brian-a-au/aa-health-duckdb) and the other Adobe Analytics tools keep their profiles in `~/.aa/orgs/` instead. The two folders are kept apart on purpose, because an Analytics credential and a CJA credential often differ in APIs, product profiles and scopes. When one credential has both APIs, put a copy of its `config.json` in each folder, or a link to it, so a rotated secret only needs to change in one place:

```
mkdir -p ~/.cja/orgs/prod
ln -s ~/.aa/orgs/prod/config.json ~/.cja/orgs/prod/config.json
```

[sdr-grader](https://github.com/brian-a-au/sdr-grader) and [sdr-visualizer](https://github.com/brian-a-au/sdr-visualizer) need no credential of their own. They read the JSON files that cja_auto_sdr writes.

## Permissions

The credential needs the Customer Journey Analytics API and the Adobe Experience Platform API in the Developer Console. Its technical account must be in a Customer Journey Analytics product profile in the [Adobe Admin Console](https://adminconsole.adobe.com/). The product profile must include:

- **The data views you want to check**, with their dimensions and metrics.
- **The permission for anomaly detection**, so that the expected values and anomaly flags can be fetched.
- **The Segment Creation permission**, under Reporting Tools, so that a run can count each dimension. A run counts a dimension with a segment that it sends in each request. Without the permission, Adobe may refuse the segment, and a run then checks only the metrics and the events of each dataset.

If anomaly detection is not allowed, the run still finishes, but the report has no expected values and no anomaly flags from Adobe, and it says so. A local anomaly method can still flag unusual values. See [Limited access](troubleshooting.md#limited-access).

Changes in the Admin Console can take a while to reach Customer Journey Analytics. Run `chd check --data-view <data view>` to test the setup. It names anything that is missing and explains the fix.

## What the tool does with your credential

- It only reads from Adobe. Apart from the token request, the only request that sends a body is the report request, and it only reads data.
- When it signs in, it prints where the credential came from, e.g., "Signed in using profile prod". It prints only the name of the source.
- It never writes the secret or a token to the screen, to logs, to the database or to the report. No part of the secret is printed, also not its length.
- Only `chd config` shows other values of the credential: the organization ID, the scopes, and the client ID with only its first 4 and last 4 characters.
- It never sends usage data anywhere.

Keep `config.json` out of version control. If you work from a clone of this repository, its `.gitignore` already leaves the file out.

If sign-in fails, see [Troubleshooting](troubleshooting.md#sign-in-problems).

## Adobe resources

- [Adobe Developer Console](https://developer.adobe.com/console/)
- [Adobe Admin Console](https://adminconsole.adobe.com/)
- [OAuth Server-to-Server credentials](https://developer.adobe.com/developer-console/docs/guides/authentication/ServerToServerAuthentication/)
- [Customer Journey Analytics APIs](https://developer.adobe.com/cja-apis/docs/)
