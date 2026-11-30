# World Population Explorer, 1950–2100

**Live population tickers and interactive Tableau dashboards built on the UN's official population data, refreshed automatically by a Python pipeline on GitHub Actions.**

**[Open the live site](https://baker-2.github.io/world-population-explorer/)** · **[Tableau Public workbook](https://public.tableau.com/views/WorldPopulationExplorer19502100/PopulationDashboard)**

![The live site: clicking countries on the map and the scatter updates the live tickers](Assets/Webpage_Recording.gif)

*Click a country on the map or a bubble on the scatter and the live tickers follow. Change the year and they switch from LIVE to fixed HISTORICAL or PROJECTED values.*

`Python` `pandas` `Tableau Public` `Tableau Embedding API v3` `JavaScript` `GitHub Actions` `Google Sheets API` `GitHub Pages`

---

## What it does

- **Live tickers.** Population, births, deaths and net migration for the world, any continent or any of 237 countries, counting up second by second.
- **150 years of data.** Pick any year from 1950 to 2100 and the tickers switch to that year's fixed UN figures, labelled *historical* or *projected*.
- **Two dashboards, one page.** *Population* (where people live and how that changes) and *Drivers* (why it changes: fertility, life expectancy, births vs deaths, migration), switched with tabs on the page.
- **Two-way link.** Choose a country in the page's dropdown and the dashboard follows. Click a country on the dashboard and the tickers follow. Year works the same way. **Back to now** resets both to the world, live.
- **Hands-off refresh.** A scheduled GitHub Action reruns the pipeline every month, checks the numbers, and commits new data only when something changed.

![Population dashboard: live tickers above a map, population trend, top 20 countries and male vs female split](Assets/Population_Dashboard.png)

## Key findings (UN WPP 2024, medium scenario)

| | |
|---|---|
| **World population peaks in 2084** at about **10.3 billion**, the same year deaths first outnumber births. | It was 2.5 billion in 1950 and is about 8.3 billion in 2026. |
| **Africa's share of humanity nearly doubles**, from 19% in 2026 to 37% in 2100 (1.6 → 3.8 billion). | Africa, Northern America and Oceania are still growing in 2100. |
| **Asia peaks in 2054** (about 5.3 billion), then shrinks. | **Europe already peaked in 2020** (about 750 million) and falls to about 590 million by 2100. |
| **Jordan** grew from about 440,000 people in 1950 to 11.6 million in 2026, and is projected to reach 21.3 million by 2100. | Births in Jordan are still about 6 times deaths today (223k vs 38k in 2026). By 2100 they are almost level. |

![Animated scatter: fertility vs life expectancy for every country, 1950 to 2100](Assets/Scatter_Plot_Animation.gif)

*Every country's fertility rate against its life expectancy, year by year. Countries move from the top left (many children, short lives) to the bottom right (few children, long lives) at very different times.*

![Drivers dashboard: fertility vs life expectancy, births vs deaths, migration top and bottom 10](Assets/Drivers_Dashboard.png)

---

## How it works

```
UN WPP 2024 CSV (67 columns, every location 1950–2100, figures in thousands)
        │
        ▼
refresh_data.py  (pandas: load → clean → build tables → quality checks)
        │
        ├──► data/ticker.json  + data/history.json ──► index.html on GitHub Pages (live tickers)
        │
        └──► Google Sheet "World Population Pipeline" ──► Tableau Public workbook
                                                               │
                                                               ▼
                                              embedded in index.html (two-way link)

GitHub Actions: runs the script on the 1st of every month at 06:00 UTC (and on demand)
```

| File | What it is |
|---|---|
| [`world_population_pipeline.ipynb`](world_population_pipeline.ipynb) | The exploration notebook (Google Colab) where the pipeline was built and checked step by step. |
| [`refresh_data.py`](refresh_data.py) | The same pipeline as a script, split into functions, so it can run unattended. |
| [`.github/workflows/refresh-data.yml`](.github/workflows/refresh-data.yml) | The monthly GitHub Action. |
| [`index.html`](index.html) | The web page: tickers, embedded dashboards, and the JavaScript that links them. |
| [`data/`](data/) | `ticker.json` (this year to +5, 1,464 rows) and `history.json` (every location, 1950–2100, 37,082 rows). |

---

## The interesting parts, with code

### 1. Turning the UN's ID tree into continents

The UN file has no "continent" column. Instead every place points at its parent: Jordan → Western Asia → Asia. One lookup table and two `map` calls walk up the tree for every row at once.

```python
loc = (df[["LocID", "Location", "LocTypeName", "ParentID"]]
       .drop_duplicates("LocID")
       .set_index("LocID"))
df["subregion"] = df["ParentID"].map(loc["Location"])                    # one step up
df["continent"] = df["ParentID"].map(loc["ParentID"]).map(loc["Location"])  # two steps up

# "Northern America" has no row of its own in the file, so its lookups are empty.
df["continent"] = df["continent"].fillna("Northern America")
```

Only rows of type `Country/Area` are kept for countries, so aggregates like "Western Asia" are never double counted. World totals use the UN's own World rows rather than a sum, so they match official UN figures exactly.

### 2. Giving every year an end point

A live ticker needs to know where the population starts (1 January this year) and where it ends (1 January next year). Instead of a loop, the Jan 1 column is copied, every year is shifted back by one, and the two are joined:

```python
df_next = df_all_locations[["iso3", "year", "pop_jan1"]].rename(
    columns={"pop_jan1": "pop_jan1_next"})
df_next["year"] -= 1          # the 2027 value is now labelled 2026
df_ticker = df_ticker.merge(df_next, on=["iso3", "year"], how="left")
```

The ticker file holds this year plus the next five, so the site rolls over at New Year by itself, with no refresh needed.

### 3. Quality checks that stop bad data from going live

If the UN ever changes its file, the pipeline should fail loudly rather than publish wrong numbers:

```python
assert df_ticker["pop_jan1_next"].notna().all(), "Missing next-year population"
assert n == EXPECTED_LOCATIONS, f"Ticker: expected {EXPECTED_LOCATIONS} locations, got {n}"
assert abs(continents_total - world_total) < 1000, "Continents don't add up to World"
```

Because the script stops on a failed check, the GitHub Action fails, nothing is committed, and the live site keeps its last good data.

### 4. Live numbers from yearly data

The UN publishes yearly figures. The page spreads them evenly across the year, using the real length of the current year, so leap years are handled for free:

```js
function yearFraction(now = Date.now()) {
  const y = new Date(now).getUTCFullYear();
  return (now - Date.UTC(y, 0, 1)) / (Date.UTC(y + 1, 0, 1) - Date.UTC(y, 0, 1));
}

// Population: straight line between 1 Jan this year and 1 Jan next year
pop: rec.pop_jan1 + (rec.pop_jan1_next - rec.pop_jan1) * yearFraction()
```

The numbers redraw on every animation frame, but only touch the page when the text actually changes, which keeps the loop cheap.

### 5. A two-way link between the page and Tableau

The page talks to the embedded workbook through the Tableau Embedding API v3. Page → Tableau sets the dashboard's `Country Selector` parameter. Tableau → page listens for that parameter (and the Year filter) changing:

```js
// Page → Tableau
await viz.workbook.changeParameterValueAsync('Country Selector', 'Jordan');

// Tableau → Page
viz.addEventListener(TableauEventType.ParameterChanged, async (event) => {
  const p = await event.detail.getParameterAsync();
  if (p.name === 'Country Selector') setPlace(isoByName.get(p.currentValue.value));
});
```

The page keeps one small `state` object (place and year). Every control, on either side, changes the state and then redraws, so the tickers and the dashboard can never disagree.

### 6. A monthly refresh that only commits real changes

```yaml
on:
  schedule:
    - cron: "0 6 1 * *"      # 06:00 UTC on the 1st of every month
  workflow_dispatch:          # manual "Run workflow" button
...
      - name: Commit if data changed
        run: |
          git add data/ticker.json data/history.json
          if git diff --staged --quiet; then
            echo "No changes in data, nothing to commit."
          else
            git commit -m "Monthly data refresh $(date -u +%Y-%m-%d)"
            git push
          fi
```

The same run writes four tabs to Google Sheets (`history`, `world`, `ticker`, and a `meta` tab with the source and refresh time), using a service account key stored as a GitHub secret. Without the secret, the script simply skips that step.

---

## Design decisions and trade-offs

- **Notebook first, then a script.** The notebook is where each step was explored and checked by eye. The script is the same logic split into small functions, so it can run on a schedule without Colab.
- **JSON for the page, Google Sheets for Tableau.** The page needs small, fast files it can load directly. Tableau Public can't read files from GitHub, but it can connect to a Google Sheet.
- **Honest limitation: the Tableau refresh is manual.** Tableau Public's "Keep data in sync" option stayed unavailable for this Google Sheets connection, so the workbook is republished by hand. In practice that costs little: the UN releases a new edition of this dataset about every two years, and the live tickers, which do change every year, come from the JSON files that the Action updates automatically.
- **Live numbers are estimates.** They spread each year's totals evenly, so they show the right yearly total but not seasonal patterns. The page says so under the tickers.
- **Accessibility.** The tickers deliberately don't use `aria-live`, because a screen reader announcing a number that changes every second would be unusable.

## Run it yourself

```bash
git clone https://github.com/BAKER-2/world-population-explorer.git
cd world-population-explorer
pip install -r requirements.txt
python refresh_data.py          # downloads the UN file and rewrites data/*.json
python -m http.server 8000      # then open http://localhost:8000
```

Google Sheets is optional: set a `GOOGLE_SERVICE_ACCOUNT` environment variable containing a service account key, and share a sheet named "World Population Pipeline" with that account.

## Data source

United Nations, Department of Economic and Social Affairs, Population Division (2024). *World Population Prospects 2024*, Demographic Indicators, Medium variant. Years up to 2023 are estimates; 2024 onward are UN projections (flagged as `is_projection` in the data).

## Author

**Baker Husein**, data and product analyst · [Tableau Public](https://public.tableau.com/app/profile/baker.husein) · [GitHub](https://github.com/BAKER-2)

## AI Use Disclaimer

This project was designed by the author, Baker Husein: the idea, the data pipeline approach, the choice of metrics and dashboards, and the live tickers, including how they are calculated from the UN's yearly figures. Claude (Anthropic's AI assistant) supported the work in three places: debugging the pipeline notebook, debugging the refresh script, and building the HTML web page, where the author's experience is still limited. Every AI-assisted change was reviewed and tested by the author, who can explain each part of the code.
