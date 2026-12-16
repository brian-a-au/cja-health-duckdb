"""Make the README slideshow (docs/showcase.gif and docs/showcase.png).

Every slide is a part of the real report, rendered from synthetic data made in this
script. No Adobe API, credential or customer data is used. Needs Google Chrome and
FFmpeg on this computer.

Run: uv run python scripts/make_showcase.py --out docs
"""

from __future__ import annotations

import argparse
import math
import random
import shutil
import subprocess
import tempfile
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from chd.api.reports import DailyValue
from chd.catalog import Component, Dataset, Group, build_catalog, catalog_groups
from chd.render.html import render_html
from chd.store import Store
from chd.summary import build_view

TODAY = date(2026, 11, 7)
YESTERDAY = TODAY - timedelta(days=1)
DAYS = [TODAY - timedelta(days=91 - i) for i in range(92)]
FPS = 8
CHROME_PATHS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome",
    "chromium",
]

METRICS = [
    "Product Views",
    "Cart Adds",
    "Cart Removals",
    "Checkouts",
    "Orders",
    "Revenue",
    "Sign-ups",
    "Logins",
    "Searches",
    "Store Locator Uses",
    "Video Starts",
    "Video Completes",
    "Newsletter Sign-ups",
    "Wishlist Adds",
    "Coupon Uses",
    "Reviews Written",
    "Chat Starts",
    "App Crash Reports",
    "Form Starts",
    "Form Completes",
    "Downloads",
    "Legacy Promo Clicks",
    "Share Clicks",
    "Return Requests",
]
DIMENSIONS = [
    "Campaign Code",
    "Internal Search Term",
    "Product Finding Method",
    "Login Status",
    "Customer Type",
    "Page Type",
    "Form Name",
    "Video Name",
    "Store ID",
    "Promo Code",
    "Language",
    "Experiment Variant",
    "Content Category",
    "App Version",
    "Membership Tier",
    "Referral Partner",
    "Site Section",
    "Page Template",
    "Search Term",
    "Error Message",
    "Content Author",
    "Breadcrumb",
    "Device Orientation",
    "Campaign Channel",
]
PAGES = [
    "home",
    "search results",
    "category: women",
    "category: men",
    "product details",
    "cart",
    "checkout: shipping",
    "checkout: payment",
    "order confirmation",
    "sign in",
    "account: orders",
    "store locator",
    "help: returns",
    "blog: style guide",
    "category: kids",
    "category: sale",
    "wishlist",
    "account: profile",
    "help: shipping",
    "careers",
]


# What happens yesterday, to give the report something to show.
def metric_id(name: str) -> str:
    """A component ID in the form a data view gives a custom metric, e.g., metrics/cart_adds."""
    return "metrics/" + name.lower().replace("-", "_").replace(" ", "_")


def dimension_id(name: str) -> str:
    """A component ID in the form a data view gives a dimension, e.g., variables/search_term."""
    return "variables/" + name.lower().replace(" ", "_")


YESTERDAY_FACTOR = {
    metric_id("Cart Adds"): 1.95,  # spike
    metric_id("Orders"): 0.42,  # drop
    dimension_id("Campaign Code"): 0.35,  # drop
    dimension_id("Search Term"): 1.8,  # spike
    # A derived field built from Campaign Code drops with it, so its alert is listed under it.
    dimension_id("Campaign Channel"): 0.38,
    # The app dataset got fewer events, and most of its components dropped with it: a dataset
    # event.
    "dataset/ds_app": 0.55,
    metric_id("Logins"): 0.5,
    metric_id("Chat Starts"): 0.52,
}
# Components that stopped this many days before the run date, so the alerts show since when
# they have held.
STOPPED = {metric_id("App Crash Reports"): 3}
ALWAYS_ZERO = {metric_id("Legacy Promo Clicks"), dimension_id("Referral Partner")}
# A site release on Oct 15 broke 6 dimensions for 2 days. The calendar shows it as one dark
# week.
RELEASE_DAYS = (68, 69)
RELEASE_BROKE = {dimension_id(n) for n in DIMENSIONS[4:10]}
# A metric that falls a little each week. No single day stands out, so only the Slow declines
# list shows it.
SLOW_DECLINE = {metric_id("Video Completes"): 0.96}


# The datasets of the synthetic connection, and where each component comes from. The
# components of lookup and profile datasets raise no alert by default, and a derived field
# has a group of its own.
DATASETS = {
    "ds_web": Dataset("ds_web", "Web events", "event"),
    "ds_app": Dataset("ds_app", "App events", "event"),
    "ds_crm": Dataset("ds_crm", "CRM profiles", "profile"),
    "ds_content": Dataset("ds_content", "Content catalog", "lookup"),
}
SOURCE_OF = {
    metric_id("App Crash Reports"): "ds_app",
    dimension_id("App Version"): "ds_app",
    dimension_id("Membership Tier"): "ds_crm",
    dimension_id("Content Author"): "ds_content",
    dimension_id("Content Category"): "ds_content",
    metric_id("Logins"): "ds_app",
    metric_id("Chat Starts"): "ds_app",
    dimension_id("Campaign Channel"): None,
}
# The fields that each derived field reads, by schema path.
DERIVED_FROM = {dimension_id("Campaign Channel"): ["campaign_code"]}
# An admin changed the ID of a metric after the earlier runs. Its schema path stayed, so run 7
# lists it as renamed. The earlier runs have the old ID.
RENAMED = {metric_id("Newsletter Sign-ups"): "metrics/email_signups"}
FIXED_PATH = {metric_id("Newsletter Sign-ups"): "newsletter.signups"}
# Events per day of each event dataset, before the weekly pattern.
DATASET_BASE = {"ds_web": 410000, "ds_app": 52000}


def _row(cid: str, name: str, kind: str) -> dict:
    """A component as the list of a data view gives it, with made-up fields."""
    path = FIXED_PATH.get(cid, cid.split("/", 1)[1])
    row = {"id": cid, "name": name, "schemaPath": path, "sourceFieldId": path}
    if kind == "metric":
        row["type"] = "int"
    dataset = SOURCE_OF.get(cid, "ds_web")
    if dataset is None:
        row["sourceFieldType"] = "derived"
        row["fieldDefinition"] = [
            {"func": "raw-field", "id": f, "label": f} for f in DERIVED_FROM.get(cid, [])
        ]
    else:
        row["dataSetIds"] = [dataset]
        row["dataSetType"] = DATASETS[dataset].type
    return row


def components() -> list[Component]:
    metrics = [_row(metric_id(n), n, "metric") for n in METRICS]
    dimensions = [_row(dimension_id(n), n, "dimension") for n in DIMENSIONS + ["Page"]]
    return build_catalog(metrics, dimensions, DATASETS)


def groups(comps: list[Component]) -> list[Group]:
    return catalog_groups(comps, DATASETS)


def dataset_series(rng: random.Random) -> list[DailyValue]:
    """The daily events of each event dataset."""
    return [v for did, base in DATASET_BASE.items() for v in series(rng, "dataset/" + did, base)]


def series(rng: random.Random, cid: str, base: float) -> list[DailyValue]:
    out = []
    for i, day in enumerate(DAYS):
        weekly = 1.0 + 0.18 * math.sin(2 * math.pi * (day.weekday() + 1) / 7)
        trend = 1.0 + 0.10 * i / len(DAYS)
        expected = base * weekly * trend * SLOW_DECLINE.get(cid, 1.0) ** (i / 7)
        if cid in ALWAYS_ZERO:
            out.append(DailyValue(cid, day, 0.0, 0.0, 0.0, 0.0, False))
            continue
        value = expected * rng.uniform(0.86, 1.14)
        if day == YESTERDAY and cid in YESTERDAY_FACTOR:
            value = expected * YESTERDAY_FACTOR[cid]
        if (TODAY - day).days <= STOPPED.get(cid, 0):
            value = 0.0
        if i in (44, 45) and cid in (metric_id("Product Views"), "variables/page"):
            value = expected * 0.3  # an old tracking outage, flagged in the chart
        if i in RELEASE_DAYS and cid in RELEASE_BROKE:
            value = expected * 0.15
        upper, lower = expected * 1.28, expected * 0.74
        value = round(value)
        out.append(
            DailyValue(
                cid, day, float(value), expected, upper, lower, value > upper or value < lower
            )
        )
    return out


def build_store(
    path: Path, name: str = "Example Retail", version: str = "0.1.0"
) -> tuple[Store, int]:
    """A database with the synthetic runs. name is the name of the data view, and version
    the version of chd that each run records."""
    rng = random.Random(7)
    store = Store.open(path)
    comps = components()
    values: list[DailyValue] = []
    # The numbers come in the order of the names above, so they stay the same when the
    # catalog sorts the components another way.
    for cid in [metric_id(n) for n in METRICS] + [dimension_id(n) for n in DIMENSIONS + ["Page"]]:
        base = rng.choice([800, 1500, 3200, 6400, 12000, 24000, 52000])
        values += series(rng, cid, base)
    values += [
        DailyValue("individual/1", v.day, v.value, v.expected, v.upper, v.lower, v.anomaly)
        for v in series(rng, "variables/page", 310000)
    ]
    values += dataset_series(rng)
    add_earlier_runs(store, comps, values, name, version)
    rid = store.create_run(
        "example.prod",
        name,
        None,
        TODAY,
        "US/Pacific",
        version,
    )
    store.add_pair(rid, "variables/page", "metrics/occurrences", "Page", "Occurrences", "int")
    store.add_components(rid, comps)
    store.add_groups(rid, groups(comps))
    store.add_datasets(rid, list(DATASETS.values()))
    store.add_daily_values(rid, values)
    current = [(i + 1, p, float(round(32000 * 0.82**i))) for i, p in enumerate(PAGES)]
    hist_order = (
        PAGES[:3] + [PAGES[4], PAGES[3]] + PAGES[5:12] + [PAGES[13], PAGES[12]] + PAGES[14:19]
    )
    historical = [(i + 1, p, float(round(2_900_000 * 0.82**i))) for i, p in enumerate(hist_order)]
    store.add_top_items(rid, "current", current)
    store.add_top_items(rid, "historical", historical)
    store.finish_run(rid, "ok")
    return store, rid


def add_earlier_runs(
    store: Store,
    comps: list[Component],
    values: list[DailyValue],
    name: str = "Example Retail",
    version: str = "0.1.0",
) -> None:
    """Daily runs for the 6 run dates before TODAY, from the same daily values.

    They come first, so the main run is run 7, and the Earlier runs table has something to show.
    """
    old = [replace(c, id=RENAMED.get(c.id, c.id)) for c in comps]
    for back in range(6, 0, -1):
        today = TODAY - timedelta(days=back)
        rid = store.create_run("example.prod", name, None, today, "US/Pacific", version)
        store.add_components(rid, old)
        store.add_groups(rid, groups(comps))
        store.add_datasets(rid, list(DATASETS.values()))
        start, end = today - timedelta(days=91), today - timedelta(days=1)
        store.add_daily_values(
            rid,
            [
                replace(v, component_id=RENAMED.get(v.component_id, v.component_id))
                for v in values
                if start <= v.day <= end and not v.component_id.startswith("individual/")
            ],
        )
        store.finish_run(rid, "ok")


# Each slide: step label, headline, description, proof lines, setup script, parts to keep.
SCENES = [
    (
        "Glance",
        "Yesterday,<br>at a glance.",
        "See how many components were checked, how many Adobe flagged, and which ones had no data.",
        "Summary tiles<br>Status with an icon and a label",
        "",
        [".page-head", "#tiles"],
        "light",
    ),
    (
        "Calendar",
        "Find the<br>bad day.",
        "A calendar of 13 weeks shows the days when many components broke at once. Choose a day to see which ones.",
        "Alerts by day, for the whole data view<br>One DuckDB query over every day",
        (
            "document.querySelector('#calendar rect[data-day=\"2026-10-15\"]')"
            ".dispatchEvent(new MouseEvent('click', {bubbles: true}));"
        ),
        [".calendar-card"],
        "light",
    ),
    (
        "Trend",
        "Spot the<br>outliers.",
        "Each chart shows 90 days of values against the range Adobe expected. Flagged days stand out.",
        "Adobe's method or a local one<br>Chosen day and weekday average",
        (
            "var s=document.getElementById('metric-pick');s.value='metrics/orders';"
            "s.dispatchEvent(new Event('change'));"
        ),
        ["#panel-components .charts"],
        "light",
    ),
    (
        "Datasets",
        "Start with<br>the source.",
        "See the events of each dataset first. When one dataset drops, its components drop with it.",
        "Events by dataset<br>From the Dataset ID dimension",
        "",
        ["#datasets-host"],
        "light",
    ),
    (
        "Components",
        "Every metric<br>and dimension.",
        "Compare each component with its weekday average. Show only the flagged ones.",
        "13 weeks in each row<br>Find any component",
        "document.getElementById('flagged-only').click();",
        ["#panel-components .controls", ".table-tools", "#tables"],
        "light",
    ),
    (
        "Alerts",
        "Know what<br>to check.",
        "A dataset that dropped is named first. A derived field is listed under the field it is built from, so one break counts once.",
        "Dataset events · Since when each alert held<br>Copy the summary into an email or chat",
        "document.getElementById('tab-alerts').click();",
        [
            "#alerts .dataset-events",
            "#alerts section[aria-labelledby=unusual-title]",
        ],
        "light",
    ),
    (
        "Detail",
        "A closer<br>look.",
        "See the top values of one dimension and how each one moved.",
        "Page by Occurrences<br>Top 100 values with their movement",
        "document.getElementById('tab-individual').click();",
        [
            "details:has(#top100-title) > summary",
            "details:has(#top100-title) > .hint",
            "#top100",
        ],
        "light",
    ),
    (
        "Offline",
        "One file.<br>Light or dark.",
        "Open the report in any browser. It loads nothing from the internet, and the data stays on your computer.",
        "Local DuckDB file + one HTML file<br>No server · No network requests",
        "",
        [".page-head", "#tiles", "#status"],
        "dark",
    ),
]
SECONDS = 4.5
SCREENSHOT_TRIES = 5

# Keep only the chosen parts of the page, in order, at the top of the body.
KEEP_JS = """
(function(sel){
  var keep = sel.map(function(s){ var n = document.querySelector(s);
    if (!n) throw new Error('missing ' + s);
    var c = n.cloneNode(true);
    // A clone does not keep what a select shows, so copy each chosen option across.
    var from = n.querySelectorAll('select'), to = c.querySelectorAll('select');
    for (var i = 0; i < from.length; i++) to[i].selectedIndex = from[i].selectedIndex;
    return c; });
  var body = document.body;
  while (body.firstChild) body.removeChild(body.firstChild);
  keep.forEach(function(n){ n.hidden = false; body.appendChild(n); });
  body.style.paddingTop = '18px';
})(%s);
"""

FRAME = """<!doctype html><html lang="en"><meta charset="utf-8"><style>
:root { --ink:#15171a; --paper:#fcfcfb; --headline:#f0efec; --body:#c3c2b7; --muted:#9a998f;
  --faint:#6b6a64; --accent:#6da7ec; --line:#2c2c2a;
  --serif:"Charter","Iowan Old Style","Source Serif Pro",Georgia,serif;
  --ui:-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;
  --mono:"SF Mono",Menlo,Consolas,monospace; }
* { box-sizing:border-box; } body { margin:0; background:var(--ink); }
.stage { position:relative; width:1120px; height:720px; overflow:hidden; background:var(--ink);
  color:var(--headline); font-family:var(--ui); }
header { position:absolute; inset:36px 40px auto; display:flex; align-items:center;
  justify-content:space-between; }
.brand { display:flex; align-items:center; gap:11px; font-size:15px; font-weight:600; }
.brand b { width:19px; height:19px; border-radius:5px; background:var(--accent); }
.tag { font-size:10.5px; font-weight:500; letter-spacing:.18em; color:var(--muted);
  text-transform:uppercase; }
.story { position:absolute; left:40px; top:150px; width:272px; }
.kicker { color:var(--accent); font-size:11px; font-weight:600; letter-spacing:.14em;
  text-transform:uppercase; }
h1 { font-family:var(--serif); font-size:44px; font-weight:500; line-height:1.06;
  letter-spacing:-.02em; margin:22px 0 20px; }
.description { font-size:16px; line-height:1.6; color:var(--body); margin:0; }
.proof { border-top:1px solid var(--line); margin-top:26px; padding-top:18px;
  font-family:var(--mono); font-size:12px; line-height:1.9; color:var(--muted); }
.window { position:absolute; top:96px; left:348px; width:732px; height:552px;
  background:var(--paper); border-radius:12px; overflow:hidden; border:1px solid rgba(0,0,0,.4);
  box-shadow:0 26px 50px -20px rgba(0,0,0,.6); }
.window.dark { background:#0d0d0d; }
.bar { height:38px; background:#efede4; display:flex; align-items:center; gap:7px;
  padding:0 16px; border-bottom:1px solid #dbd8cc; }
.window.dark .bar { background:#232321; border-bottom-color:#2c2c2a; }
.dot { width:9px; height:9px; border-radius:50%; }
.dot:nth-child(1){background:#c89184}.dot:nth-child(2){background:#cbae79}
.dot:nth-child(3){background:#8faa85}
.filename { margin-left:11px; color:#8a8a82; font:11px/1 var(--mono); }
.shot { display:block; width:732px; }
footer { position:absolute; bottom:27px; left:40px; right:40px; display:flex;
  align-items:center; justify-content:space-between; }
.steps { display:flex; gap:18px; font-size:11px; letter-spacing:.06em; text-transform:uppercase;
  color:var(--muted); }
.steps span { display:inline-flex; gap:8px; } .steps b { font-family:var(--mono);
  font-weight:400; font-size:10px; color:var(--faint); }
.steps span.on { color:var(--headline); } .steps span.on b { color:var(--accent); }
.disclosure { font-size:10.5px; letter-spacing:.03em; color:var(--faint); }
</style><div class="stage">
<header><div class="brand"><b></b> cja-health-duckdb</div>
<div class="tag">Customer Journey Analytics · Data view health</div></header>
<div class="story"><div class="kicker">{{kicker}}</div><h1>{{title}}</h1>
<p class="description">{{description}}</p><div class="proof">{{proof}}</div></div>
<div class="window {{theme}}"><div class="bar"><i class="dot"></i><i class="dot"></i>
<i class="dot"></i><span class="filename">chd_example.prod_2026-11-07_run7.html · excerpt</span></div>
<img class="shot" src="{{shot}}" alt=""></div>
<footer><div class="steps">{{steps}}</div>
<div class="disclosure">Synthetic data · Actual report excerpts</div></footer>
</div></html>"""


def chrome() -> str:
    for p in CHROME_PATHS:
        if Path(p).exists() or shutil.which(p):
            return p
    raise RuntimeError("Google Chrome or Chromium is required")


def screenshot(
    browser: str, page: Path, out: Path, width: int, height: int, scale: int, dark: bool = False
) -> None:
    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        # Its own profile, so a Chrome that is already open does not get in the way.
        f"--user-data-dir={out.parent / 'profile'}",
        "--hide-scrollbars",
        "--allow-file-access-from-files",
        f"--force-device-scale-factor={scale}",
        f"--window-size={width},{height}",
        f"--screenshot={out}",
    ]
    cmd += (
        ["--force-dark-mode", "--blink-settings=preferredColorScheme=0"]
        if dark
        else ["--blink-settings=preferredColorScheme=1"]
    )
    # Chrome sometimes fails to take a screenshot, e.g., while the screen is locked. Try again.
    for attempt in range(SCREENSHOT_TRIES):
        done = subprocess.run(cmd + [page.as_uri()], check=False, capture_output=True)
        if done.returncode == 0 and out.exists():
            return
    raise RuntimeError(f"Chrome could not take the screenshot {out.name} (exit {done.returncode})")


def excerpt_html(html: str, scene: tuple) -> str:
    """The report with the scene's setup run and only the parts the scene shows left."""
    _step, _title, _desc, _proof, setup, keep, theme = scene
    theme_js = f"document.querySelector('[data-theme-choice={theme}]').click();"
    script = setup + theme_js + KEEP_JS % repr(keep)
    return html.replace("</body>", f"<script>{script}</script></body>")


def frame_html(i: int, shot_name: str) -> str:
    """The slide for scene i, around the screenshot of its excerpt."""
    step, title, desc, proof, _setup, _keep, theme = SCENES[i]
    steps = "".join(
        f'<span class="{"on" if j == i else ""}"><b>{j + 1:02d}</b> {s[0]}</span>'
        for j, s in enumerate(SCENES)
    )
    fields = {
        "kicker": f"{i + 1:02d} / {step}",
        "title": title,
        "description": desc,
        "proof": proof,
        "theme": theme,
        "shot": shot_name,
        "steps": steps,
    }
    text = FRAME
    for key, value in fields.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def make(out_dir: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required")
    browser = chrome()
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="chd-showcase-") as tmp:
        work = Path(tmp)
        store, rid = build_store(work / "showcase.duckdb")
        html = render_html(build_view(store, rid))
        stills = []
        for i, scene in enumerate(SCENES):
            page = work / f"excerpt{i}.html"
            page.write_text(excerpt_html(html, scene), encoding="utf-8")
            # Excerpts render at 920 CSS pixels wide and are scaled to the 732 pixel window.
            shot = work / f"excerpt{i}.png"
            screenshot(browser, page, shot, 920, 650, 2, dark=scene[6] == "dark")
            frame = work / f"frame{i}.html"
            frame.write_text(frame_html(i, shot.name), encoding="utf-8")
            still = work / f"scene{i}.png"
            screenshot(browser, frame, still, 1120, 720, 1)
            stills.append(still)
        shutil.copyfile(stills[0], out_dir / "showcase.png")
        listing = work / "scenes.txt"
        listing.write_text(
            "".join(f"file '{s}'\nduration {SECONDS}\n" for s in stills) + f"file '{stills[-1]}'\n",
            encoding="utf-8",
        )
        total = SECONDS * len(stills)
        # A thin progress line along the bottom edge, moving left to right over the loop.
        graph = (
            f"[0:v]fps={FPS},format=rgb24[v];"
            f"color=c=0x6da7ec:s=1120x2:r={FPS}[bar];"
            f"[v][bar]overlay=x='-1120+1120*t/{total}':y=718:shortest=1[o];"
            "[o]split[a][b];[a]palettegen=stats_mode=full[p];"
            "[b][p]paletteuse=dither=none:diff_mode=rectangle"
        )
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(listing),
                "-filter_complex",
                graph,
                "-t",
                str(total),
                "-loop",
                "0",
                str(out_dir / "showcase.gif"),
            ],
            check=True,
        )
        store.con.close()
    print(f"Wrote {out_dir / 'showcase.gif'} ({total:g}s) and {out_dir / 'showcase.png'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("docs"))
    make(parser.parse_args().out)


if __name__ == "__main__":
    main()
