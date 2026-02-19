# Airbnb Price Predictor

AI/ML project that predicts nightly prices for Airbnb listings based on location, size, and other features.

## What's in here

- `scraper.py` - scrapes Airbnb listings from multiple cities

## Data

Scraped from 10 cities:

**Czech Republic:** Prague, Brno, Karlovy Vary

**Poland:** Warsaw, Krakow, Wroclaw, Gdansk

**Germany:** Berlin, Munich, Dresden

Each listing has:
- coordinates (lat/lng)
- price per night
- bedrooms, beds, bathrooms
- guest capacity
- rating and review count
- superhost status

## Stack

- Python
- Playwright (Firefox)

## Running the scraper

```bash
cd airbnb-scraper
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install firefox
python scraper.py
```

Takes a while. The scraper tries multiple date ranges to maximize price availability.
