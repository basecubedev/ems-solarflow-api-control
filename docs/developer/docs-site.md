# Documentation website

The pages under `docs/` are also published as a website on GitHub Pages, at
<https://basecubedev.github.io/ems-solarflow-api-control/>. It adds navigation
tabs, full-text search and a dark mode. [Zensical](https://zensical.org/) builds
it from the same Markdown that GitHub shows, so `docs/` stays the only source.
Write pages for GitHub as before; a link that works there works on the site.
The one known exception is the second of two identical headings, which GitHub
anchors as `#name-1` and the site as `#name_1`. The build fails on such a link
rather than publishing it broken.

## Build and preview locally

```bash
python3 -m pip install -r requirements-docs.txt -r requirements.txt
python3 scripts/docs_site.py stage
zensical serve                     # http://localhost:8000/ems-solarflow-api-control/
```

`zensical serve` watches the staging directory, not `docs/`, so rerun `stage`
after editing a page. CI runs the full sequence, the dashboard demo included:

```bash
python3 scripts/docs_site.py stage
zensical build --clean --strict
npm ci
npm run build:dashboard-demo
python3 scripts/build_dashboard_demo.py build/docs-site/dashboard-demo
python3 scripts/docs_site.py check
```

The stage and the site land under `build/` and Zensical keeps its cache in
`.cache/`; git and Docker ignore both.

## The dashboard demo

The site serves the EMS dashboard at `dashboard-demo/`, with sample data, so a reader can
click through it before installing anything:
<https://basecubedev.github.io/ems-solarflow-api-control/dashboard-demo/>. Only the
dashboard is in it; the Admin console and the Appliance Manager are not.

It is the real dashboard, not a copy. `npm run build:dashboard-demo` builds
`frontend/dashboard-demo/` to `build/dashboard-demo/`: the dashboard's own
sources and build recipe, with relative addresses so the page works under any
path, behind an entry that installs the demo first. Nothing of it is committed.
[`scripts/build_dashboard_demo.py`](../../scripts/build_dashboard_demo.py)
then writes the answers of the local preview
([`serve_dashboard_preview.py`](developer.md#local-dashboard-preview)) beside
it for one changeable autumn day, read at 14:00 in Berlin on 21 October 2026,
with two example schedules, each backup's details and restore plan, and the
session signed in and signed out. The day comes from
[`scripts/dashboard_demo_day.py`](../../scripts/dashboard_demo_day.py), a small
deterministic model: the sun's real course over the preview's place, clouds
passing in front of it, a household's appliances, and the EMS steering two
devices, WR1 with PV and a 0.96 kWh battery and WR2, an AC battery. Over the
last 24 hours the history shows both batteries charging and discharging,
shared by their usable energy and gently near the reserve as
[Battery Balancing](../technical/control-logic.md#battery-balancing) and
[Battery Care](../technical/control-logic.md#battery-care) describe, WR2
charging from WR1's PV once WR1 is full, the batteries resting near their
reserve at night and the grid covering what the EMS may not; the live values
play the 45 minutes from 14:00 in 20-second frames, WR2 charging while
clouds pass and the dishwasher starts, and then play again. Its snapshots are
built with the preview's own functions. The snapshot, the history, the control
explanation and the period cards of today and yesterday are the day's. The
last 7 days, 4 weeks and 12 months and the lifetime stay the preview's
figures, each holding at least what today and yesterday hold; the months and
the years are the preview's as they stand. The demo's build imports the preview
and through it parts of the EMS, so the website's build installs
`requirements.txt` beside Zensical; `tests/test_dashboard_demo.py` holds every
package that build imports to the two files.

In the browser, `frontend/dashboard-demo/answers.js` answers the dashboard's
requests to `/api/…` from those files, on a clock held at that instant, and
polls the live values instead of streaming them. Every change is refused in
words (*This is a demo: nothing is saved.*) with a status the dashboard does
not read as an ended session. Signing out and in again works, on the page only.
What the EMS computes from what was typed, or packs on request, is not in the
demo: the schedule editor's preview says *Not in the demo: this needs a running
EMS.*, the battery calculator says the EMS does not answer, and the support
bundle that it failed. A note at the top of the page says what it is and
links the first-day guide; the page below it moves down by its height.

`python3 scripts/build_dashboard_demo.py --serve 8768` builds the demo into a
temporary directory and serves it at
`http://127.0.0.1:8768/ems-solarflow-api-control/dashboard-demo/`, the path the website
gives it; the browser tests in `tests/e2e-dashboard/demo.spec.ts` read it
there. [`tests/test_dashboard_demo.py`](../../tests/test_dashboard_demo.py)
pairs the demo with the preview: every read the preview serves is written out
or answered by name.

## What the script does

`stage` copies the files under `docs/` that git tracks or would track to the
staging directory `docs_dir` in [`zensical.toml`](../../zensical.toml).
Gitignored notes such as `docs/develop/` stay out. While copying it rewrites
every link outside code that the site could not serve. That covers inline
links and images, reference definitions, and `href`, `src` and `poster` in raw
HTML:

- A link to a file outside `docs/` goes to that file on GitHub. Images use the
  raw URL so they still render.
- A link to a directory goes to its `index.md` or `README.md` when it has one
  inside `docs/`, and to the directory on GitHub otherwise.
- A link that leaves `docs/` and comes back, such as `../docs/user/faq.md`, is
  written relative to the page, because the stage is not called `docs`.

The branch is the one named in `edit_uri`, so source links and the "Edit this
page" button point at the same tree. A link to a file that does not exist is
left alone; `zensical build --strict` and
[`tests/test_docs_local_links.py`](../../tests/test_docs_local_links.py) report
it.

`check` reads every built page and fails for each local `href`, `src` or
`poster` that names no file of the site, or names an anchor that page does not
have.

Two settings in `zensical.toml` keep a page that reads right on GitHub right on
the site:

- `use_directory_urls = false` serves a page as `<page>.html` beside the others,
  so a relative path in raw HTML, such as a `<video poster>`, resolves as it
  does on GitHub.
- `toc.slugify` uses `pymdownx.slugs.slugify`, which builds heading anchors the
  way GitHub does, double dashes included.

## Headings the app links to

The apps open chapters of the guide from their pages, cards and settings
features: `frontend/shared/lib/guides.js` names each page and anchor. Renaming
or moving such a heading, or a page leaving the navigation, fails
[`tests/test_docs_in_app_guides.py`](../../tests/test_docs_in_app_guides.py);
change the topic in `guides.js` with it.

## Adding a page

Add the page to `nav` in `zensical.toml`. A page that opens a new topic also
belongs in the map in [docs/README.md](../README.md), which lists section
entry points rather than every page.
[`tests/test_docs_site.py`](../../tests/test_docs_site.py) fails for a page
under `docs/` that the navigation leaves out, unless it is a redirect stub
(`# Moved`) or on that test's short list of asset notes.

## Publishing

Two workflows run the same build:

- [`.github/workflows/docs-site.yml`](../../.github/workflows/docs-site.yml)
  (**Repo docs site**) builds and checks the site on every pull request. Its
  **Repo docs site gate** job is the one name to require.
- [`.github/workflows/docs-site-publish.yml`](../../.github/workflows/docs-site-publish.yml)
  (**Repo docs site publish**) builds the site on every push to `main` and
  deploys it to GitHub Pages. It can also be started by hand, but only a run
  on `main` deploys.

GitHub Pages has to be switched on once in the repository settings, under
**Settings → Pages → Build and deployment → Source: GitHub Actions**. Until
then the deploy job fails, while the build job still reports whether the site
builds.
