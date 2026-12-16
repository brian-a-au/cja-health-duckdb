"""Email the latest alerts for one or more data views.

Usage:
    uv run python docs/examples/send_alerts.py DATABASE DATA_VIEW [DATA_VIEW ...] [--segment ID]
        [--threshold 0.30] [--spike-threshold 0.50]
        [--anomaly-method adobe] [--anomaly-sensitivity normal] [--new-only] [--always]
    uv run python docs/examples/send_alerts.py DATABASE --all [--segment ID]
    uv run python docs/examples/send_alerts.py --test

It needs chd from the package cja-health-duckdb. Run it from a clone of the
cja-health-duckdb repository, where uv run already has chd. Without a clone, download this file
and run it with chd added, e.g., uv run --with cja-health-duckdb python send_alerts.py ...
It gets its alerts from the command chd alerts --format json, which holds the rules, the
anomaly methods and the variables below.
The script looks for chd in the Python that runs it first, then for the chd program on PATH.

It reads the latest run of each data view that ended "ok" or "partial". It takes data view IDs
and a segment ID, not names. It builds one HTML email with a plain text part, with one section
for each data view that has alerts, a warning or a data-view-wide event. It sends nothing on a day
without alerts unless --always asks for it. Each section lists the alerts that are new on the
day first, and says since when each alert has held, e.g., "since 2026-11-04, 8 days".

When many components of a data view have the same kind of alert, chd alerts calls them a
data-view-wide event, e.g., when the data of the whole data view stopped. A section then starts with
one line for each event, e.g., "356 of the 356 components that collected data had a value of 0
on 2026-11-11", and lists only the first 5 alerts of the event. The other alerts follow under
"Other alerts". The subject still counts every alert.

--all uses every data view that has a finished run in the database.
Without --segment it uses the latest runs without a segment. --threshold is the large drop
percent as a share, e.g., 0.30 for 30 percent, the default. --spike-threshold is the large spike
percent as a share, e.g., 0.50 for 50 percent, the default. The script gives them to chd alerts
as the exact percent, e.g., 0.275 as 27.5.

--anomaly-method chooses the method that flags the unusual values, as on chd run. The default
is adobe, which uses the flags that Adobe returned. weekday-median, weekday-iqr and
weekday-trend are computed by chd from the daily values of the run. --anomaly-sensitivity is
low, normal or high, as on chd run. The default is normal. It works only with a local method,
so with adobe, low or high stops the script with exit code 1. The email names the method, and
the sensitivity when it is not normal.

Without these two options, chd alerts reads the variables CHD_ANOMALY_METHOD and
CHD_ANOMALY_SENSITIVITY, as chd run does. Set them once in a scheduled job, so that the reports
and the email use the same method. An option wins over its variable, and an empty variable
counts as not set. An unknown value in a variable stops the script with exit code 1.

--new-only lists only the alerts that are new on the day. A data-view-wide event that started
earlier keeps its line, so a data view whose data stopped days ago is still named.

A data view whose latest finished run is old gets a warning at the top
of its section, e.g., when the runs after it failed. The section is sent also when the data view
has no alerts, and the script then exits with 1.

A data view ID that has no finished run gets a warning, also when no data view has alerts and
without --always. The script then exits with 1. With --segment, the email names the segment.

--always sends a short all-clear message when there are no alerts, so that a day without an
email means that the job did not run. --test sends a test message to check the mail settings.
It needs SMTP_HOST, MAIL_FROM and MAIL_TO, reads no alerts and does not need chd.

To send, set SMTP_HOST, SMTP_PORT (default 587), MAIL_FROM and MAIL_TO, and SMTP_USER and
SMTP_PASSWORD when the server needs a login. With SMTP_HOST but without MAIL_FROM or MAIL_TO,
it names the missing settings, sends nothing and exits with 1. Without SMTP_HOST, it writes the
message to alerts.eml in the current folder instead, so you can open it and check it first.
The script turns on encryption with STARTTLS and checks the certificate of the server and its
host name. It waits at most 60 seconds for the server. When it cannot send, e.g., the server
refuses the login, it prints one line that says why and exits with 1.

Exit codes, so a scheduler can tell the cases apart:
    0  it sent or wrote a message
    1  something is wrong, e.g., a data view has no finished run, or the latest finished run of a
       data view is old. The other data views and the warnings are still sent.
       A wrong option also exits with 1 and prints the usage. So does an email that could not
       be sent, or SMTP_HOST without MAIL_FROM or MAIL_TO.
    2  there were no alerts, and --always was not given
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import shutil
import smtplib
import ssl
import subprocess
import sys
import unicodedata
from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation
from email.message import EmailMessage
from importlib import metadata
from pathlib import Path

HEADERS = ["Alert", "Component", "ID", "Weekday average", "Actual", "Change", "Since"]
# The email lists this many alerts of each data-view-wide event, as chd alerts does.
EVENT_SHOWN = 5

# How long the script waits for the mail server, in seconds.
SMTP_TIMEOUT = 60

# The exit codes of chd alerts.
CHD_ALERTS, CHD_ERROR, CHD_USAGE, CHD_NO_ALERTS = 0, 1, 2, 4

NEEDS_CHD = (
    "This script needs chd, from the package cja-health-duckdb. Install it, "
    "e.g., with uv tool install cja-health-duckdb, or run the script with it added, e.g., "
    "uv run --with cja-health-duckdb python send_alerts.py."
)
OLD_CHD = (
    "The chd that this script found has no alerts command, so it is not the chd of "
    "cja-health-duckdb. Install it, e.g., with uv tool install cja-health-duckdb."
)
NEW_ONLY_NEEDS = (
    "The chd that this script found does not know --new-only, so it is not the chd of "
    "cja-health-duckdb. Install it, e.g., with uv tool install cja-health-duckdb."
)
TEST_SETTINGS = ("SMTP_HOST", "MAIL_FROM", "MAIL_TO")
# The settings that sending needs besides SMTP_HOST. Only alerts.eml has made-up addresses.
SEND_SETTINGS = ("MAIL_FROM", "MAIL_TO")


# Characters that would move the cursor, start a new line or turn the text around in a terminal:
# controls, line and paragraph separators, and the marks that change the direction of text. This
# is the rule of inert() in chd.text, copied so that the script needs nothing else from chd.
_UNSAFE_CATEGORIES = ("Cc", "Zl", "Zp")
_DIRECTION_MARKS = set("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def inert(text: object) -> str:
    """The text with each character that could change how a terminal shows it as "?".

    The script prints a data view ID from chd's JSON with it.
    """
    return "".join(
        "?" if unicodedata.category(c) in _UNSAFE_CATEGORIES or c in _DIRECTION_MARKS else c
        for c in str(text)
    )


def _number(v: float | None) -> str:
    return "No data" if v is None else f"{v:,.0f}"


def _round(v: float | None, digits: int = 0) -> float | None:
    """v rounded as DuckDB's round() does it: half away from zero, e.g., 2.5 to 3.

    It rounds the exact value of the number. 12.35 is stored as a number a little below 12.35,
    so it gives 12.3, as DuckDB 2.0.1 does.
    """
    if v is None or not math.isfinite(v):
        return v
    # The precision holds every digit of the largest number before the point.
    exact = Decimal(v).quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP, Context(prec=400))
    return float(exact)


def _share(text: str, top: float = 1.0) -> str:
    """An argparse type for a share from above 0 to top. It keeps the text, so that chd alerts
    gets the exact share, see _percent_text()."""
    try:
        value = float(text)
        _percent_text(text)
    except (ValueError, InvalidOperation):
        value = -1.0
    if not 0 < value <= top:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a share between 0 and {top:g}. Write 0.30 for 30 percent."
        )
    return text


def _spike_share(text: str) -> str:
    return _share(text, 2.0)


def _percent(share: float) -> str:
    """The share as a percent for the email, as chd alerts writes it, e.g., 0.275 as "27.5%"
    and 0.3 as "30%"."""
    return f"{share * 100:g}%"


def _percent_text(share: str) -> str:
    """The share as a percent, written as a decimal, e.g., "0.275" as "27.5".

    It moves the decimal point and does not round, so chd alerts gets exactly the share that
    the option gave.
    """
    sign, digits, exponent = Decimal(share.strip()).as_tuple()
    return format(Decimal((sign, digits, int(exponent) + 2)), "f")


class _Parser(argparse.ArgumentParser):
    """Exits with 1 on a wrong option, not argparse's 2, which here means "no alerts"."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def _parser() -> argparse.ArgumentParser:
    p = _Parser(description="Email the latest chd alerts for data views.")
    p.add_argument("database", nargs="?", help="The chd DuckDB file.")
    p.add_argument("data_view_ids", nargs="*", metavar="DATA_VIEW", help="A data view ID.")
    p.add_argument("--all", action="store_true", help="Every data view with a finished run.")
    p.add_argument(
        "--threshold",
        type=_share,
        default="0.30",
        help="The large drop percent as a share (default 0.30).",
    )
    p.add_argument(
        "--spike-threshold",
        type=_spike_share,
        default="0.50",
        help="The large spike percent as a share, up to 2 (default 0.50).",
    )
    p.add_argument("--segment", help="Use the latest runs with this segment ID.")
    # chd alerts checks these two, and reads the variables when they are not given.
    p.add_argument(
        "--anomaly-method",
        metavar="METHOD",
        help="The method that flags the unusual values (default CHD_ANOMALY_METHOD, else adobe).",
    )
    p.add_argument(
        "--anomaly-sensitivity",
        metavar="LEVEL",
        help="How wide the range of a local method is. It does not apply to adobe "
        "(default CHD_ANOMALY_SENSITIVITY, else normal).",
    )
    p.add_argument(
        "--new-only",
        action="store_true",
        help="List only the alerts that are new on the day.",
    )
    p.add_argument(
        "--always",
        action="store_true",
        help="Send a short all-clear message when there are no alerts.",
    )
    p.add_argument(
        "--test",
        action="store_true",
        help="Send a test message to check the mail settings. It reads no alerts.",
    )
    return p


def _chd_command() -> list[str] | None:
    """How to start chd: from the Python that runs this script, else the chd program on PATH.

    The first keeps the script and chd at the same version in a clone of the repository.
    """
    try:
        metadata.version("cja-health-duckdb")
    except metadata.PackageNotFoundError:
        found = shutil.which("chd")
        return [found] if found else None
    return [sys.executable, "-m", "chd.cli"]


def _chd_options(args: argparse.Namespace) -> list[str]:
    """The options of chd alerts for the options of this script. Each value follows its option
    after "=", so that a value that starts with a dash is not read as an option."""
    options = [f"--db={args.database}", "--format=json"]
    options += [f"--change-alert={_percent_text(args.threshold)}"]
    options += [f"--spike-alert={_percent_text(args.spike_threshold)}"]
    if args.all:
        options.append("--all-data-views")
    options += [f"--data-view={data_view_id}" for data_view_id in args.data_view_ids]
    if args.segment is not None:
        options.append(f"--segment={args.segment}")
    if args.anomaly_method is not None:
        options.append(f"--anomaly-method={args.anomaly_method}")
    if args.anomaly_sensitivity is not None:
        options.append(f"--anomaly-sensitivity={args.anomaly_sensitivity}")
    if args.new_only:
        options.append("--new-only")
    return options


def _flagged_by(method: str, label: str, sensitivity: str) -> str:
    """The sentences that say which method flagged the unusual values. label is the name of
    the method that chd alerts gives, e.g., "Weekday median"."""
    if method == "adobe":
        return "Adobe's anomaly detection flagged the unusual values."
    level = "" if sensitivity == "normal" else f" with {sensitivity} sensitivity"
    return (
        f"The {label} method{level} flagged the unusual values. chd computes this method from "
        "the daily values of the run."
    )


def _since(a: dict) -> str:
    """Since when an alert has held, e.g., "since 2026-11-04, 8 days" or "new on 2026-11-11".
    It is empty with chd 0.1.11, which does not give it."""
    if "is_new" not in a:
        return ""
    if a["is_new"]:
        return f"new on {a['since']}"
    days = "1 day" if a["days"] == 1 else f"{a['days']} days"
    if a["at_least"]:
        return f"since {a['since']} or earlier, at least {days}"
    return f"since {a['since']}, {days}"


def _also(a: dict) -> str:
    """The derived fields whose alerts chd lists under this alert, e.g., "Also listed here, built
    from it: dropped to zero: Page type (variables/page_type).", or nothing. It is empty with
    chd versions that do not give them."""
    found = a.get("also") or []
    if not found:
        return ""
    listed = "; ".join(f"{d['alert']}: {d['name']} ({d['component_id']})" for d in found)
    return f"Also listed here, built from it: {listed}."


def _rows(run: dict) -> list[tuple]:
    """The rows of one data view's alerts for the email: alert, name, ID, weekday average, actual,
    change in percent, since when it held, whether it is new, its data-view-wide event, and day.
    The new alerts come first. Then the alerts come by kind, and the large drops and spikes come
    with the largest drop first. The event is None outside an event, and with chd 0.1.12 and
    older, which do not give it. The field before the day names the derived fields listed under
    it."""
    rows = []
    for a in run["alerts"]:
        pct = None if a["pct_vs_usual"] is None else _round(a["pct_vs_usual"] * 100, 1)
        usual = _round(a["usual"])
        new = bool(a.get("is_new"))
        rows.append(
            (a["alert"], a["name"], a["component_id"], usual, a["value"], pct, _since(a), new)
            + (a.get("event"), _also(a), run["day"])
        )
    rows.sort(key=lambda r: (r[5] is None, r[5] or 0.0))
    rows.sort(key=lambda r: r[0], reverse=True)
    rows.sort(key=lambda r: not r[7])
    return rows


def _table(rows: list[tuple]) -> tuple[list[str], str]:
    """The plain text lines and the HTML table for one data view's alerts."""
    text = []
    cells = []
    for alert, name, cid, usual, value, pct, since, _new, _event, also, _day in rows:
        change = "" if pct is None else f"{pct:+.1f}%"
        shown = [_number(usual), _number(value)]
        line = f"- {alert}: {name} ({cid}), weekday average {shown[0]}, actual {shown[1]} {change}"
        text.append(f"{line}, {since}" if since else line)
        if also:
            text.append(f"  {also}")
        cells.append([alert, f"{name}. {also}" if also else name, cid, *shown, change, since])
    th = "".join(f"<th style='text-align:left;padding:4px 8px'>{h}</th>" for h in HEADERS)
    trs = "".join(
        "<tr>"
        + "".join(f"<td style='padding:4px 8px'>{html.escape(str(c))}</td>" for c in row)
        + "</tr>"
        for row in cells
    )
    return text, f"<table style='border-collapse:collapse'><tr>{th}</tr>{trs}</table>"


def _segment(segment_id: str | None) -> str:
    """The words that name the segment after a data view, e.g., ", segment s300_x", or nothing."""
    return f", segment {segment_id}" if segment_id else ""


def _before_on(segment_id: str | None) -> str:
    """The words that name the segment before "on" and a day, e.g., ", segment s300_x,"."""
    return f"{_segment(segment_id)}," if segment_id else ""


def missing_line(data_view_id: str, segment_id: str | None = None) -> str:
    """The line for a data view that has no finished run in the database, with the segment of the
    runs when there is one."""
    if segment_id:
        return (
            f"There is no finished run of {data_view_id} with the segment {segment_id} in the database. "
            "Check the data view ID and the segment ID, or run chd runs to list the runs."
        )
    return (
        f"There is no finished run of {data_view_id} in the database. Check the data view ID, or run "
        "chd runs to list the runs."
    )


def _missing(args: argparse.Namespace, runs: list[dict]) -> list[str]:
    """The data views that were asked for and have no finished run."""
    found = {run["data_view_id"] for run in runs}
    return [
        data_view_id
        for data_view_id in dict.fromkeys(args.data_view_ids)
        if data_view_id not in found
    ]


def _message(subject: str, text: list[str], parts: list[str]) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ.get("MAIL_FROM", "chd@localhost")
    msg["To"] = os.environ.get("MAIL_TO", "you@example.com")
    msg.set_content("\n".join(text).rstrip() + "\n")
    msg.add_alternative("".join(parts), subtype="html")
    return msg


def build(
    sections: list[tuple[str, str, list[tuple]]],
    threshold: float,
    spike: float,
    flagged_by: str,
    events: dict[str, list[dict]] | None = None,
    warnings: dict[str, tuple[str, str | None]] | None = None,
    new_only: bool = False,
    missing: list[str] | None = None,
    segment_id: str | None = None,
    dataset_events: dict[str, list[dict]] | None = None,
) -> EmailMessage:
    """One email. Each section is (data_view_id, data view name, alert rows), for a data view with alerts, a
    warning or a data-view-wide event. flagged_by is the sentence that names the anomaly method.
    events gives the data view events of each data view by its data_view_id, as chd alerts gives them. A
    section with events starts with each event and its first EVENT_SHOWN alerts, and then
    lists the other alerts. warnings gives the day of the alerts of each data view by its data_view_id, and
    the warning of chd alerts for an old run, or None. new_only says that the rows hold only the
    new alerts. missing names the data views that have no finished run. segment is the segment
    ID of the runs, or None. dataset_events gives the dataset events of each data view by its
    data_view_id. Each gets one line after the data-view-wide events."""
    events = events or {}
    dataset_events = dataset_events or {}
    warnings = warnings or {}
    total = sum(len(rows) for _, _, rows in sections)
    new = "new " if new_only else ""
    seg = _segment(segment_id)
    if total == 0 and not (missing or any(w for _day, w in warnings.values())):
        # With new_only: only data view events that hold since an earlier day.
        subject = (
            f"CJA Health: a data-view-wide event goes on in {sections[0][0]}{seg}"
            if len(sections) == 1
            else f"CJA Health: data view events go on in {len(sections)} data views{seg}"
        )
    elif total == 0:
        # Only warnings and events without new alerts. A missing data view counts too.
        data_views = len(sections) + len(missing or [])
        subject = (
            f"CJA Health warning for {sections[0][0]}{seg}"
            if data_views == 1
            else f"CJA Health warnings for {data_views} data views{seg}"
        )
    elif len(sections) == 1:
        data_view_id, _name, rows = sections[0]
        where = f"{data_view_id}{_before_on(segment_id)}"
        subject = f"{total} {new}CJA Health alerts for {where} on {rows[0][-1]}"
    else:
        subject = f"{total} {new}CJA Health alerts for {len(sections)} data views{seg}"
    rules = (
        f"A large drop is more than {_percent(threshold)} below the weekday average, and a "
        f"large spike is more than {_percent(spike)} above it. The weekday average is the "
        f"average of the same weekday in the 12 weeks before. {flagged_by}"
    )
    text = [subject, "", rules, ""]
    parts = [f"<p>{html.escape(subject)}. {html.escape(rules, quote=False)}</p>"]
    for data_view_id in missing or []:
        line = missing_line(data_view_id, segment_id)
        text += [line, ""]
        parts.append(f"<p><b>Warning:</b> {html.escape(line)}</p>")
    for data_view_id, name, rows in sections:
        day, warning = warnings.get(data_view_id, (rows[0][-1] if rows else "", None))
        data_view = f"{name} ({data_view_id}){seg}, {day}"
        if not rows:
            heading = f"{data_view}: no {new}alerts"
        elif new_only:
            heading = f"{data_view}: {len(rows)} new alerts"
        else:
            heading = f"{data_view}: {len(rows)} alerts"
            if any(r[6] for r in rows):
                heading += f", {sum(1 for r in rows if r[7])} new"
        text.append(heading)
        parts.append(f"<h3>{html.escape(heading)}</h3>")
        if warning:
            text.append(f"Warning: {warning}")
            parts.append(f"<p><b>Warning:</b> {html.escape(warning, quote=False)}</p>")
        mine = events.get(data_view_id, [])
        for event in mine:
            said = f"Data-view-wide event: {event['text']}"
            these = [r for r in rows if r[8] == event["event"]]
            if not these:
                # With new_only: the event holds since an earlier day.
                none = f"None of its alerts are new on {day}."
                text += [said, none]
                parts.append(f"<p>{html.escape(said, quote=False)}</p><p>{html.escape(none)}</p>")
                continue
            lines, table = _table(these[:EVENT_SHOWN])
            text += [said, *lines]
            parts.append(f"<p>{html.escape(said, quote=False)}</p>{table}")
            # An event has at least 10 alerts, so at least 5 are left out.
            more = len(these) - EVENT_SHOWN
            if more > 0:
                left = (
                    "1 more alert of this event is"
                    if more == 1
                    else f"{more} more alerts of this event are"
                )
                line = f"{left} not listed. chd alerts --every-alert lists them all."
                text.append(line)
                parts.append(f"<p>{html.escape(line, quote=False)}</p>")
        for event in dataset_events.get(data_view_id, []):
            said = f"Dataset event: {event['text']}"
            text.append(said)
            parts.append(f"<p>{html.escape(said, quote=False)}</p>")
        others = [r for r in rows if not mine or r[8] is None]
        if others:
            lines, table = _table(others)
            if mine:
                text.append("Other alerts:")
                parts.append("<p>Other alerts</p>")
            text += lines
            parts.append(table)
        text.append("")
    return _message(subject, text, parts)


def all_clear(
    runs: list[dict],
    new_only: bool,
    missing: list[str] | None = None,
    segment_id: str | None = None,
) -> EmailMessage:
    """The short email for a day without alerts, with one line for each data view. A data view in
    missing has no finished run, so the email is then a warning and not an all-clear. runs may
    then be empty. segment is the segment ID of the runs, or None."""
    new = "new " if new_only else ""
    seg = _segment(segment_id)
    missing = missing or []
    if len(missing) == 1:
        subject = f"CJA Health warning for {missing[0]}{seg}"
    elif missing:
        subject = f"CJA Health warnings for {len(missing)} data views{seg}"
    else:
        where = runs[0]["data_view_id"] if len(runs) == 1 else f"{len(runs)} data views"
        subject = f"No {new}CJA Health alerts for {where}{seg}"
    lines = [missing_line(data_view_id, segment_id) for data_view_id in missing] + [
        f"No {new}alerts for {run['data_view_name'] or run['data_view_id']} ({run['data_view_id']})"
        f"{_before_on(segment_id)} on {run['day']}."
        for run in runs
    ]
    return _message(
        subject,
        [subject, "", *lines],
        [f"<p>{html.escape(line)}</p>" for line in [subject + ".", *lines]],
    )


def test_message() -> EmailMessage:
    """The email of --test."""
    msg = EmailMessage()
    msg["Subject"] = "CJA Health test message"
    msg["From"] = os.environ["MAIL_FROM"]
    msg["To"] = os.environ["MAIL_TO"]
    msg.set_content(
        "chd can send alerts to this address. This is a test message from send_alerts.py. It "
        "holds no alerts.\n"
    )
    return msg


def _port() -> int | None:
    """The port from SMTP_PORT, 587 by default, or None when it is not a port number."""
    try:
        port = int(os.environ.get("SMTP_PORT") or "587")
    except ValueError:
        return None
    return port if 0 < port < 65536 else None


def _send_problem(error: Exception, step: str) -> str:
    """One plain line about why sending failed. step is what the script was doing: "connect",
    "tls", "login" or "send". The line names only the kind of error, because the text of an
    error can hold a server reply, an address or a character of the password."""
    if isinstance(error, smtplib.SMTPAuthenticationError):
        return "The mail server refused the login. Check SMTP_USER and SMTP_PASSWORD."
    if isinstance(error, ssl.SSLCertVerificationError):
        return (
            "The certificate of the mail server could not be checked, so the script did not "
            "send. Check that SMTP_HOST is the name in the certificate of the server."
        )
    if isinstance(error, TimeoutError):
        return f"The mail server did not answer within {SMTP_TIMEOUT} seconds."
    if isinstance(error, UnicodeError) and step == "login":
        return (
            "SMTP_USER and SMTP_PASSWORD must hold only ASCII characters, because the mail "
            "login takes no other."
        )
    if isinstance(error, smtplib.SMTPNotSupportedError) and step == "login":
        return (
            "The mail server does not offer a login (AUTH). Leave out SMTP_USER and "
            "SMTP_PASSWORD when the server needs no login."
        )
    if isinstance(error, smtplib.SMTPNotSupportedError) and step == "send":
        return (
            "The mail server does not take an address that is not ASCII (SMTPUTF8). Check "
            "MAIL_FROM and MAIL_TO."
        )
    if isinstance(error, smtplib.SMTPNotSupportedError):
        return "The mail server does not offer STARTTLS, so the script did not send."
    return (
        f"Could not send the email ({type(error).__name__}). Check SMTP_HOST, SMTP_PORT, "
        "MAIL_FROM and MAIL_TO."
    )


def _deliver(msg: EmailMessage, host: str) -> str | None:
    """Sends the email to the server host. None when it was sent, else the line that says why
    not."""
    port = _port()
    if port is None:
        return "SMTP_PORT must be a port number from 1 to 65535, e.g., 587."
    step = "connect"
    try:
        with smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT) as smtp:
            step = "tls"
            # The default context checks the certificate of the server and its host name.
            smtp.starttls(context=ssl.create_default_context())
            if os.environ.get("SMTP_USER"):
                step = "login"
                smtp.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            step = "send"
            smtp.send_message(msg)
    # A UnicodeError, e.g., for a password that is not ASCII, is a ValueError. Its text holds a
    # character of the password, so the script names only the kind of error.
    except (OSError, ValueError, smtplib.SMTPException) as error:
        return f"{_send_problem(error, step)} Nothing was sent to {host}."
    return None


def _send(msg: EmailMessage, what: str) -> bool:
    """Sends the email, or writes alerts.eml without SMTP_HOST. what names what it holds, e.g.,
    "13 alerts". False when it could not send."""
    host = os.environ.get("SMTP_HOST")
    if not host:
        Path("alerts.eml").write_bytes(bytes(msg))
        print(f"Wrote alerts.eml with {what}. Set SMTP_HOST to send it.")
        return True
    problem = _deliver(msg, host)
    if problem:
        print(problem, file=sys.stderr)
        return False
    print(f"Sent {what} to {msg['To']}.")
    return True


def _warnings(n: int) -> str:
    return "the warning" if n == 1 else "the warnings"


def _events(n: int) -> str:
    return "the event message" if n == 1 else "the event messages"


def _unset(settings: tuple[str, ...]) -> str:
    """The settings that are not set, e.g., "MAIL_FROM and MAIL_TO", or "" when all are set."""
    missing = [name for name in settings if not os.environ.get(name)]
    if len(missing) < 2:
        return "".join(missing)
    return ", ".join(missing[:-1]) + " and " + missing[-1]


def _send_test() -> int:
    """--test: sends the test message. It needs the settings of TEST_SETTINGS."""
    names = _unset(TEST_SETTINGS)
    if names:
        print(f"--test needs SMTP_HOST, MAIL_FROM and MAIL_TO. Set {names}.", file=sys.stderr)
        return 1
    msg = test_message()
    problem = _deliver(msg, os.environ["SMTP_HOST"])
    if problem:
        print(problem, file=sys.stderr)
        return 1
    print(f"Sent a test message to {msg['To']}.")
    return 0


def _chd_environment() -> dict[str, str]:
    """The environment for chd: a copy of this one, with PYTHONIOENCODING=utf-8.

    On Windows, chd would write to the pipe in the code page of the system, e.g., cp1252. The
    script reads what chd writes as UTF-8, so chd must write UTF-8 too.
    """
    return {**os.environ, "PYTHONIOENCODING": "utf-8"}


def main(argv: list[str]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.test:
        return _send_test()
    if args.database is None:
        parser.error("give the chd DuckDB file")
    if bool(args.data_view_ids) == args.all:
        parser.error("give one or more data view IDs, or --all, but not both")
    # With SMTP_HOST the script sends, so it needs real addresses. It stops before it reads the
    # alerts, so that a scheduled job fails also on a day without alerts.
    names = _unset(SEND_SETTINGS) if os.environ.get("SMTP_HOST") else ""
    if names:
        print(
            f"Sending needs MAIL_FROM and MAIL_TO when SMTP_HOST is set. Set {names}. "
            "Nothing was sent.",
            file=sys.stderr,
        )
        return 1
    command = _chd_command()
    if command is None:
        print(NEEDS_CHD, file=sys.stderr)
        return 1
    done = subprocess.run(
        [*command, "alerts", *_chd_options(args)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_chd_environment(),
    )
    if done.returncode == CHD_USAGE:
        if "invalid choice: 'alerts'" in done.stderr:
            print(OLD_CHD, file=sys.stderr)
            return 1
        if "unrecognized arguments: --new-only" in done.stderr:
            print(NEW_ONLY_NEEDS, file=sys.stderr)
            return 1
        # A wrong --anomaly-method or --anomaly-sensitivity: chd names the values it takes.
        last = done.stderr.strip().splitlines()[-1] if done.stderr.strip() else ""
        parser.error(last.partition("error: ")[2] or last)
    sys.stderr.write(done.stderr)
    if done.returncode not in (CHD_ALERTS, CHD_ERROR, CHD_NO_ALERTS):
        return 1
    if done.returncode == CHD_ERROR and not done.stdout.strip():
        # e.g., the database is in use, or --all found no finished run. chd said why.
        return 1
    try:
        runs = json.loads(done.stdout)["runs"]
    except (ValueError, KeyError, TypeError):
        print(
            "chd alerts did not give its alerts as JSON. Run it by hand to see why.",
            file=sys.stderr,
        )
        return 1
    sections = []
    events = {}
    dataset_events = {}
    warnings = {}
    new = "new " if args.new_only else ""
    for run in runs:
        # chd 0.1.12 and older give no events, and chd 0.1.15 and older no warning. An event
        # without new alerts, with --new-only, still gets its section.
        if run["alerts"] or run.get("warning") or run.get("events"):
            sections.append(
                (run["data_view_id"], run["data_view_name"] or run["data_view_id"], _rows(run))
            )
            events[run["data_view_id"]] = run.get("events", [])
            # chd versions before the dataset events give no dataset_events.
            dataset_events[run["data_view_id"]] = run.get("dataset_events") or []
            warnings[run["data_view_id"]] = (run["day"], run.get("warning"))
        if not run["alerts"]:
            print(f"No {new}alerts for {inert(run['data_view_id'])}.")
    stale = any(run.get("stale") for run in runs)
    sent = False
    missing = _missing(args, runs)
    # Every run of chd alerts has the segment of --segment, so the first run names it.
    segment_id = runs[0].get("segment_id") if runs else args.segment
    if sections:
        first = runs[0]
        said = _flagged_by(first["method"], first["method_name"], first["sensitivity"])
        msg = build(
            sections,
            float(args.threshold),
            float(args.spike_threshold),
            said,
            events,
            warnings,
            args.new_only,
            missing,
            segment_id,
            dataset_events,
        )
        count = sum(len(rows) for _, _, rows in sections)
        if count:
            what = f"{count} alerts"
        elif missing or any(w for _day, w in warnings.values()):
            what = _warnings(len(sections))
        else:
            what = _events(1)
        if not _send(msg, what):
            return 1
        sent = True
    elif missing or (runs and args.always):
        # A data view without a finished run gets its warning also without --always.
        what = _warnings(len(missing)) if missing else "the all-clear message"
        if not _send(all_clear(runs, args.new_only, missing, segment_id), what):
            return 1
        sent = True
    elif runs:
        print("Nothing to send.")
    if done.returncode == CHD_ERROR or stale or missing:
        return 1
    return 0 if sent else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
