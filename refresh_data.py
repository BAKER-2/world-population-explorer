"""
World Population Explorer: data refresh script.

Downloads the UN World Population Prospects (WPP 2024, Medium variant) file,
cleans it, and writes the two files the web page reads:
  data/ticker.json   this year to +5, start and end points for the live tickers
  data/history.json  every location and year 1950 to 2100, for the year slider

Optionally also writes the tables to a Google Sheet (for Tableau Public),
but only when a Google service account key is provided in the environment.

Run it with:  python refresh_data.py
"""

# IMPORTS
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd


# SETTINGS
# Everything that might change later sits at the top, in one place.
URL = ("https://population.un.org/wpp/assets/Excel%20Files/"
       "1_Indicator%20(Standard)/CSV_FILES/WPP2024_Demographic_Indicators_Medium.csv.gz")

# Paths are built from this file's own location, so the script works the same
# whether it is run from the repo folder, from another folder, or by GitHub Actions.
REPO_DIR = Path(__file__).resolve().parent
DATA_DIR = REPO_DIR / "data"

LAST_MEASURED_YEAR = 2023      # years after this are UN projections
EXPECTED_LOCATIONS = 244       # 237 countries + 6 continents + World
SHEET_NAME = "World Population Pipeline"

# Columns kept from the 67 in the UN file
COLS = ["Location", "ISO3_code", "continent", "subregion", "Time",
        "TPopulation1Jan", "TPopulation1July",                   # headcount
        "Births", "Deaths", "NetMigrations", "NatChange",        # drivers of change
        "PopDensity", "PopSexRatio", "MedianAgePop",             # structure
        "LEx", "TFR", "IMR", "CBR", "CDR", "PopGrowthRate"]      # rates

# The UN reports these in THOUSANDS; they get converted to whole numbers.
COUNTS = ["TPopulation1Jan", "TPopulation1July",
          "Births", "Deaths", "NetMigrations", "NatChange"]

RENAME = {
    "Location": "country", "ISO3_code": "iso3", "Time": "year",
    "TPopulation1Jan": "pop_jan1", "TPopulation1July": "pop_mid",
    "Births": "births", "Deaths": "deaths",
    "NetMigrations": "net_migration", "NatChange": "natural_change",
    "PopDensity": "density_km2", "PopSexRatio": "males_per_100_females",
    "MedianAgePop": "median_age", "LEx": "life_expectancy",
    "TFR": "fertility_rate", "IMR": "infant_mortality",
    "CBR": "birth_rate_per_1000", "CDR": "death_rate_per_1000",
    "PopGrowthRate": "growth_rate_pct"}

# Columns the year slider needs in history.json
HIST_COLS = ["pop_mid", "births", "deaths", "net_migration"]


# STEP 1: LOAD
def load_raw():
    """Download the UN file straight from its URL (pandas unzips .gz itself)."""
    print("Downloading UN WPP 2024 file...")
    df = pd.read_csv(URL, low_memory=False)
    print(f"  {len(df):,} rows loaded")
    return df


# STEP 2: CLEAN
def add_geography(df):
    """Add subregion and continent to every row by walking the UN's ID tree
    (Jordan -> Western Asia -> Asia)."""
    loc = (df[["LocID", "Location", "LocTypeName", "ParentID"]]
           .drop_duplicates("LocID")
           .set_index("LocID"))
    df["subregion"] = df["ParentID"].map(loc["Location"])
    df["continent"] = df["ParentID"].map(loc["ParentID"]).map(loc["Location"])

    # "Northern America" has no row of its own in the file, so its lookups are empty.
    df["subregion"] = df["subregion"].fillna("Northern America")
    df["continent"] = df["continent"].fillna("Northern America")
    return df


def tidy(frame):
    """Keep the 20 useful columns, convert thousands to people, readable names."""
    frame = frame[COLS].copy()
    frame[COUNTS] = (frame[COUNTS] * 1000).round()
    frame = frame.rename(columns=RENAME)
    frame["is_projection"] = frame["year"] > LAST_MEASURED_YEAR
    return frame


def build_countries_and_world(df):
    """Countries only (no aggregates, to avoid double counting) and the UN's
    own official World rows."""
    df_countries = tidy(df[df["LocTypeName"] == "Country/Area"])

    df_world_raw = df[df["LocTypeName"] == "World"].copy()
    df_world_raw["continent"] = "World"
    df_world_raw["subregion"] = "World"
    df_world_raw["ISO3_code"] = "WLD"
    df_world = tidy(df_world_raw)
    return df_countries, df_world


# STEP 3: TICKER TABLE
def build_ticker(df_all_locations, year):
    """This year to +5 for every location, with each year's end point
    (next year's Jan 1) and continent totals added."""
    df_ticker = df_all_locations[df_all_locations["year"].between(year, year + 5)][
        ["country", "iso3", "continent", "year",
         "pop_jan1", "births", "deaths", "net_migration"]].copy()

    # A year's end point = next year's Jan 1. Shift years back by 1 and join.
    df_next = df_all_locations[["iso3", "year", "pop_jan1"]].rename(
        columns={"pop_jan1": "pop_jan1_next"})
    df_next["year"] -= 1
    df_ticker = df_ticker.merge(df_next, on=["iso3", "year"], how="left")

    # Continent totals: sum countries (not World) by continent + year.
    df_continents = (
        df_ticker[df_ticker["iso3"] != "WLD"]
        .groupby(["continent", "year"], as_index=False)
        [["pop_jan1", "pop_jan1_next", "births", "deaths", "net_migration"]]
        .sum())
    df_continents["country"] = df_continents["continent"]
    df_continents["iso3"] = "CONT_" + df_continents["continent"].str.upper().str.replace(" ", "_")

    df_ticker = pd.concat([df_ticker, df_continents], ignore_index=True)
    return df_ticker.sort_values(["year", "pop_jan1"], ascending=[True, False])


# STEP 4: HISTORY TABLE
def build_history(df_countries, df_all_locations):
    """Every location and year, only the columns the tickers show,
    plus continent rows summed from countries."""
    df_cont_hist = (df_countries[df_countries["year"] <= 2100]   # 2101 has only Jan 1 data
                    .groupby(["continent", "year"], as_index=False)[HIST_COLS]
                    .sum())
    df_cont_hist["iso3"] = "CONT_" + df_cont_hist["continent"].str.upper().str.replace(" ", "_")

    return pd.concat([df_all_locations[["iso3", "year"] + HIST_COLS],
                      df_cont_hist[["iso3", "year"] + HIST_COLS]],
                     ignore_index=True)


# STEP 5: QUALITY CHECKS
def check(df_ticker, df_history, year):
    """Stop with an error instead of publishing wrong numbers
    if the UN ever changes the file."""
    assert df_ticker["pop_jan1_next"].notna().all(), "Missing next-year population"

    n = df_ticker["iso3"].nunique()
    assert n == EXPECTED_LOCATIONS, f"Ticker: expected {EXPECTED_LOCATIONS} locations, got {n}"
    n = df_history["iso3"].nunique()
    assert n == EXPECTED_LOCATIONS, f"History: expected {EXPECTED_LOCATIONS} locations, got {n}"

    this_year = df_ticker[df_ticker["year"] == year]
    continents_total = this_year[this_year["iso3"].str.startswith("CONT_")]["pop_jan1"].sum()
    world_total = this_year[this_year["iso3"] == "WLD"]["pop_jan1"].iloc[0]
    assert abs(continents_total - world_total) < 1000, "Continents don't add up to World"

    gap = (df_ticker["pop_jan1_next"] - df_ticker["pop_jan1"]
           - (df_ticker["births"] - df_ticker["deaths"] + df_ticker["net_migration"]))
    print(f"  World, Jan 1 {year}: {world_total:,.0f}")
    print(f"  Largest rounding gap: {gap.abs().max():,.0f} people")
    print("  All checks passed")


# STEP 6: SAVE JSON
def save_json(df_ticker, df_history):
    """Same format as the notebook: a list of records, one object per row."""
    DATA_DIR.mkdir(exist_ok=True)
    df_ticker.to_json(DATA_DIR / "ticker.json", orient="records")
    df_history.to_json(DATA_DIR / "history.json", orient="records")
    print(f"  ticker.json:  {len(df_ticker):,} rows")
    print(f"  history.json: {len(df_history):,} rows")


# STEP 7 (OPTIONAL): GOOGLE SHEETS
def write_to_sheets(tables, year):
    """Write the tables to the Google Sheet that Tableau reads.
    Only runs if the GOOGLE_SERVICE_ACCOUNT secret is set; otherwise skipped."""
    key = os.environ.get("GOOGLE_SERVICE_ACCOUNT")
    if not key:
        print("  No GOOGLE_SERVICE_ACCOUNT set, skipping Google Sheets")
        return

    import gspread                       # imported here so it's only needed when used
    gc = gspread.service_account_from_dict(json.loads(key))
    sh = gc.open(SHEET_NAME)             # the sheet must be shared with the service account

    def write(name, frame, chunk=5000):
        frame = frame.astype(object).where(frame.notna(), "")
        try:
            ws = sh.worksheet(name)
            ws.clear()
            ws.resize(rows=len(frame) + 1, cols=len(frame.columns))
        except gspread.WorksheetNotFound:
            ws = sh.add_worksheet(name, rows=len(frame) + 1, cols=len(frame.columns))
        ws.update([frame.columns.tolist()], "A1")
        rows = frame.values.tolist()
        for i in range(0, len(rows), chunk):
            ws.update(rows[i:i + chunk], f"A{i + 2}")
        print(f"  {name}: {len(frame):,} rows written")

    for name, frame in tables.items():
        write(name, frame)

    meta = pd.DataFrame({
        "key":   ["source", "revision", "refreshed_utc", "ticker_years"],
        "value": ["UN World Population Prospects, Demographic Indicators (Medium)",
                  "WPP2024",
                  datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                  f"{year}-{year + 5}"]})
    write("meta", meta)


# MAIN
def main():
    year = datetime.now(timezone.utc).year

    df = add_geography(load_raw())
    df_countries, df_world = build_countries_and_world(df)
    df_all_locations = pd.concat([df_countries, df_world], ignore_index=True)

    print("Building tables...")
    df_ticker = build_ticker(df_all_locations, year)
    df_history = build_history(df_countries, df_all_locations)

    print("Checking...")
    check(df_ticker, df_history, year)

    print("Saving JSON...")
    save_json(df_ticker, df_history)

    print("Google Sheets...")
    write_to_sheets({"history": df_countries, "world": df_world, "ticker": df_ticker}, year)

    print("Done.")


# Run main() only when the file is run directly, not when it's imported.
if __name__ == "__main__":
    main()
