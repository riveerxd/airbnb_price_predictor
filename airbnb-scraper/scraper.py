import asyncio
import random
import csv
import re
import os
from datetime import datetime, timedelta
from playwright.async_api import async_playwright

# dates that seem to work - airbnb blocks some ranges idk why
DATE_RANGES = [
    (90, 94),   # 3 months out
    (120, 124),
    (150, 154),
    (60, 64),   # sometimes works better?
]
NUM_NIGHTS = 4  # must match the date range diff above ^

CHECK_IN = (datetime.now() + timedelta(days=90)).strftime("%Y-%m-%d")
CHECK_OUT = (datetime.now() + timedelta(days=94)).strftime("%Y-%m-%d")
OUTPUT_FILE = "airbnb_listings.csv"
URLS_FILE = "urls_collected.txt"

# tweak these if getting blocked
RESTART_BROWSER_EVERY = 40
MIN_DELAY = 1.5
MAX_DELAY = 3
LONG_BREAK_EVERY = 50
LONG_BREAK_MIN = 5
LONG_BREAK_MAX = 10

# TODO: load from json or something
CITIES = [
    # czech
    {
        "name": "Prague",
        "search_name": "Prague--Czech-Republic",
        "bounds": {"ne_lat": 50.18, "sw_lat": 49.94, "ne_lng": 14.70, "sw_lng": 14.22},
        "aliases": ["prague", "praha", "prag"],
    },
    {
        "name": "Brno",
        "search_name": "Brno--Czech-Republic",
        "bounds": {"ne_lat": 49.25, "sw_lat": 49.15, "ne_lng": 16.70, "sw_lng": 16.50},
        "aliases": ["brno", "brně"],
    },
    {
        "name": "Karlovy Vary",
        "search_name": "Karlovy-Vary--Czech-Republic",
        "bounds": {"ne_lat": 50.25, "sw_lat": 50.18, "ne_lng": 12.92, "sw_lng": 12.82},
        "aliases": ["karlovy vary", "karlsbad"],
    },
    # poland
    {
        "name": "Krakow",
        "search_name": "Krakow--Poland",
        "bounds": {"ne_lat": 50.12, "sw_lat": 49.97, "ne_lng": 20.15, "sw_lng": 19.80},
        "aliases": ["krakow", "kraków", "krakau", "cracow"],
    },
    {
        "name": "Warsaw",
        "search_name": "Warsaw--Poland",
        "bounds": {"ne_lat": 52.35, "sw_lat": 52.10, "ne_lng": 21.20, "sw_lng": 20.85},
        "aliases": ["warsaw", "warszawa", "warschau"],
    },
    {
        "name": "Wroclaw",
        "search_name": "Wroclaw--Poland",
        "bounds": {"ne_lat": 51.17, "sw_lat": 51.05, "ne_lng": 17.15, "sw_lng": 16.90},
        "aliases": ["wroclaw", "wrocław", "breslau"],
    },
    {
        "name": "Gdansk",
        "search_name": "Gdansk--Poland",
        "bounds": {"ne_lat": 54.42, "sw_lat": 54.30, "ne_lng": 18.72, "sw_lng": 18.55},
        "aliases": ["gdansk", "gdańsk", "danzig"],
    },
    # germany
    {
        "name": "Berlin",
        "search_name": "Berlin--Germany",
        "bounds": {"ne_lat": 52.68, "sw_lat": 52.34, "ne_lng": 13.76, "sw_lng": 13.08},
        "aliases": ["berlin"],
    },
    {
        "name": "Munich",
        "search_name": "Munich--Germany",
        "bounds": {"ne_lat": 48.25, "sw_lat": 48.06, "ne_lng": 11.72, "sw_lng": 11.36},
        "aliases": ["munich", "münchen", "munchen"],
    },
    {
        "name": "Dresden",
        "search_name": "Dresden--Germany",
        "bounds": {"ne_lat": 51.12, "sw_lat": 51.00, "ne_lng": 13.85, "sw_lng": 13.65},
        "aliases": ["dresden"],
    },
    # {"name": "Vienna", "search_name": "Vienna--Austria", ...}  # add later
]

GRID_ROWS = 3
GRID_COLS = 3
# tried 4x4 but too slow and gets blocked more

FIELDNAMES = [
    "id", "title", "url", "city", "latitude", "longitude",
    "price_per_night", "currency",
    "property_type", "guests", "bedrooms", "beds", "bathrooms",
    "rating", "review_count", "superhost",
    "neighborhood", "amenities", "scraped_at"
]


def generate_grid_cells(bounds, rows, cols):
    lat_step = (bounds["ne_lat"] - bounds["sw_lat"]) / rows
    lng_step = (bounds["ne_lng"] - bounds["sw_lng"]) / cols

    cells = []
    for r in range(rows):
        for c in range(cols):
            cell = {
                "sw_lat": bounds["sw_lat"] + (r * lat_step),
                "ne_lat": bounds["sw_lat"] + ((r + 1) * lat_step),
                "sw_lng": bounds["sw_lng"] + (c * lng_step),
                "ne_lng": bounds["sw_lng"] + ((c + 1) * lng_step),
            }
            cells.append(cell)
    return cells


def load_existing_urls():
    """url -> city mapping"""
    urls = {}
    if os.path.exists(URLS_FILE):
        with open(URLS_FILE, "r") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                # new format has city|url, old format just url
                if "|" in line:
                    city, url = line.split("|", 1)
                    urls[url] = city
                else:
                    urls[line] = "Unknown"
    return urls


def load_scraped_ids():
    ids = set()
    if os.path.exists(OUTPUT_FILE):
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                if row.get("id"):
                    ids.add(row["id"])
    return ids


async def random_delay(min_sec=MIN_DELAY, max_sec=MAX_DELAY):
    await asyncio.sleep(random.uniform(min_sec, max_sec))


async def safe_goto(page, url, retries=3):
    for attempt in range(retries):
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await random_delay(1, 2)
            return True
        except Exception as e:
            print(f"[!] Attempt {attempt + 1} failed: {e}")
            if attempt < retries - 1:
                await random_delay(5, 10)
    return False


async def create_browser(playwright):
    browser = await playwright.firefox.launch(headless=True)
    # browser = await playwright.chromium.launch(headless=True)  # chrome gets detected more
    context = await browser.new_context(
        viewport={"width": 1920, "height": 1080},
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:122.0) Gecko/20100101 Firefox/122.0",
        locale="en-US",
    )
    page = await context.new_page()
    return browser, context, page


async def get_listings_from_cell(page, cell, cell_num, total_cells, city_name, search_name, known_urls, urls_file_handle):
    new_count = 0

    base_url = (
        f"https://www.airbnb.com/s/{search_name}/homes"
        f"?checkin={CHECK_IN}&checkout={CHECK_OUT}"
        f"&ne_lat={cell['ne_lat']}&ne_lng={cell['ne_lng']}"
        f"&sw_lat={cell['sw_lat']}&sw_lng={cell['sw_lng']}"
        f"&search_by_map=true"
        f"&zoom_level=14"
    )

    print(f"[*] {city_name} - cell {cell_num}/{total_cells}...")

    if not await safe_goto(page, base_url):
        print(f"[!] Failed to load cell {cell_num}")
        return 0

    await random_delay(4, 6)

    # scroll to load lazy images and trigger any infinite scroll
    for _ in range(8):
        await page.evaluate("window.scrollBy(0, 600)")
        await random_delay(0.5, 1.0)

    await page.evaluate("window.scrollTo(0, 0)")
    await random_delay(1, 2)

    # grab all listing links
    links = await page.query_selector_all('a[href*="/rooms/"]')
    for link in links:
        try:
            href = await link.get_attribute("href")
            if href and "/rooms/" in href:
                listing_id = href.split("/rooms/")[1].split("?")[0]
                if listing_id.isdigit():
                    full_url = f"https://www.airbnb.com/rooms/{listing_id}"
                    if full_url not in known_urls:
                        known_urls[full_url] = city_name
                        urls_file_handle.write(f"{city_name}|{full_url}\n")
                        urls_file_handle.flush()
                        new_count += 1
        except:
            pass  # whatever, just skip it

    print(f"    [+] Found {new_count} new listings")
    return new_count


async def extract_price(page):
    """this is fragile as fuck, airbnb changes their html all the time"""
    price = "N/A"
    currency = "N/A"

    # try the booking widget first
    try:
        book_section = await page.query_selector('[data-testid="book-it-default"]')
        if book_section:
            section_text = await book_section.inner_text()
            section_text = section_text.replace('\xa0', ' ')  # nbsp bullshit

            # czech prices
            if 'for' in section_text and 'night' in section_text.lower():
                prices = re.findall(r'([\d,]+)\s*Kč', section_text)
                if prices:
                    total_price = float(prices[-1].replace(",", ""))
                    price = str(int(total_price / NUM_NIGHTS))
                    currency = "Kč"

            # other currencies
            if price == "N/A":
                prices = re.findall(r'([$€£])([\d,]+)', section_text)
                if prices and ('for' in section_text and 'night' in section_text.lower()):
                    total_price = float(prices[-1][1].replace(",", ""))
                    price = str(int(total_price / NUM_NIGHTS))
                    currency = prices[-1][0]
    except:
        pass

    # backup method - look for price display component
    if price == "N/A":
        try:
            el = await page.query_selector('[data-xray-jira-component*="Price Display"]')
            if el:
                text = await el.inner_text()
                text = text.replace('\xa0', ' ')
                prices = re.findall(r'([\d,]+)\s*Kč', text)
                if prices:
                    total_price = float(prices[-1].replace(",", ""))
                    price = str(int(total_price / NUM_NIGHTS))
                    currency = "Kč"
        except:
            pass

    # tried this but it doesnt work reliably
    # price_el = await page.query_selector('[data-testid="price-item-total"]')

    return price, currency


async def scrape_listing(page, url, city):
    try:
        listing_id = url.split("/rooms/")[1].split("?")[0]

        price = "N/A"
        currency = "N/A"
        page_content = None

        # try different dates until we find availability
        for start_offset, end_offset in DATE_RANGES:
            check_in = (datetime.now() + timedelta(days=start_offset)).strftime("%Y-%m-%d")
            check_out = (datetime.now() + timedelta(days=end_offset)).strftime("%Y-%m-%d")
            url_with_dates = f"{url}?check_in={check_in}&check_out={check_out}&adults=1"

            if not await safe_goto(page, url_with_dates):
                continue

            await random_delay(1.5, 2.5)

            price, currency = await extract_price(page)
            if price != "N/A":
                page_content = await page.content()
                break

            await random_delay(0.5, 1)

        if page_content is None:
            page_content = await page.content()

        # title
        title = "N/A"
        title_el = await page.query_selector('h1')
        if title_el:
            title = await title_el.inner_text()

        # coords from json blob in page
        latitude = "N/A"
        longitude = "N/A"
        lat_match = re.search(r'"latitude":\s*(-?[\d.]+)', page_content)
        lng_match = re.search(r'"longitude":\s*(-?[\d.]+)', page_content)
        if lat_match and lng_match:
            latitude = lat_match.group(1)
            longitude = lng_match.group(1)

        # all this regex shit will probably break eventually
        guests = re.search(r'(\d+)\s*guest', page_content, re.I)
        guests = guests.group(1) if guests else "N/A"

        bedrooms = re.search(r'(\d+)\s*bedroom', page_content, re.I)
        bedrooms = bedrooms.group(1) if bedrooms else "N/A"

        beds = re.search(r'(\d+)\s*bed[^room]', page_content, re.I)
        beds = beds.group(1) if beds else "N/A"

        baths = re.search(r'(\d+\.?\d*)\s*bath', page_content, re.I)
        baths = baths.group(1) if baths else "N/A"

        rating = "N/A"
        rating_match = re.search(r'(\d\.\d{1,2})\s*·', page_content)
        if rating_match:
            rating = rating_match.group(1)

        review_count = "N/A"
        reviews_match = re.search(r'(\d+)\s*review', page_content, re.I)
        if reviews_match:
            review_count = reviews_match.group(1)

        superhost = "Yes" if "Superhost" in page_content else "No"

        property_type = "N/A"
        type_el = await page.query_selector('h2')
        if type_el:
            property_type = await type_el.inner_text()

        # TODO: fix this, hardcoded prague lmao
        neighborhood = "N/A"
        location_el = await page.query_selector('span:has-text("Prague")')
        if location_el:
            neighborhood = await location_el.inner_text()

        # amenities - just grab whatever we can find
        amenities_list = []
        amenity_els = await page.query_selector_all('[id*="amenity"] div, [class*="amenity"] span')
        for am in amenity_els[:15]:
            try:
                am_text = await am.inner_text()
                if am_text and len(am_text) < 50:
                    amenities_list.append(am_text.strip())
            except:
                continue

        return {
            "id": listing_id,
            "title": title.strip()[:100],
            "url": url,
            "city": city,
            "latitude": latitude,
            "longitude": longitude,
            "price_per_night": price,
            "currency": currency,
            "property_type": property_type.strip()[:50],
            "guests": guests,
            "bedrooms": bedrooms,
            "beds": beds,
            "bathrooms": baths,
            "rating": rating,
            "review_count": review_count,
            "superhost": superhost,
            "neighborhood": neighborhood.strip()[:50],
            "amenities": "|".join(amenities_list[:10]),
            "scraped_at": datetime.now().isoformat()
        }

    except Exception as e:
        print(f"[!] Error scraping {url}: {e}")
        return None


async def main():
    print(f"[*] Starting Airbnb scraper")
    print(f"[*] Cities: {', '.join(c['name'] for c in CITIES)}")
    print(f"[*] Grid: {GRID_ROWS}x{GRID_COLS} = {GRID_ROWS * GRID_COLS} cells per city")

    known_urls = load_existing_urls()
    scraped_ids = load_scraped_ids()

    print(f"[*] {len(known_urls)} urls loaded, {len(scraped_ids)} already done")

    async with async_playwright() as p:
        browser, context, page = await create_browser(p)

        # hit homepage first so we look legit
        print("[*] Warming up...")
        await safe_goto(page, "https://www.airbnb.com")
        await random_delay(3, 5)

        # skip url collection if we have enough already
        MIN_URLS_TO_SKIP = 500

        if len(known_urls) >= MIN_URLS_TO_SKIP:
            print(f"[*] Already have {len(known_urls)} urls, skipping collection")
        else:
            print("[*] Collecting listing URLs...")

            with open(URLS_FILE, "a") as urls_f:
                for city in CITIES:
                    cells = generate_grid_cells(city["bounds"], GRID_ROWS, GRID_COLS)
                    print(f"\n[*] === {city['name']} ({len(cells)} cells) ===")

                    for i, cell in enumerate(cells, 1):
                        await get_listings_from_cell(
                            page, cell, i, len(cells),
                            city["name"], city["search_name"],
                            known_urls, urls_f
                        )
                        await random_delay(2, 4)

                    print(f"[+] {city['name']} done - total urls: {len(known_urls)}")

        print(f"\n[+] URL collection done, {len(known_urls)} total")

        # figure out whats left to scrape
        urls_to_scrape = [
            (url, city) for url, city in known_urls.items()
            if url.split("/rooms/")[1].split("?")[0] not in scraped_ids
        ]
        print(f"[*] {len(urls_to_scrape)} left to scrape")

        if not urls_to_scrape:
            print("[+] Nothing to do!")
            await browser.close()
            return

        print("[*] Scraping listings...")

        file_exists = os.path.exists(OUTPUT_FILE) and os.path.getsize(OUTPUT_FILE) > 0

        with open(OUTPUT_FILE, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
            if not file_exists:
                writer.writeheader()

            listings_since_restart = 0

            for i, (url, city) in enumerate(urls_to_scrape):
                listing_id_short = url.split('/rooms/')[1][:15]
                print(f"[*] {i+1}/{len(urls_to_scrape)}: {city} - {listing_id_short}...")

                # restart browser every N listings or it gets weird
                if listings_since_restart >= RESTART_BROWSER_EVERY:
                    print(f"\n[*] Restarting browser...")
                    await browser.close()
                    await random_delay(5, 10)
                    browser, context, page = await create_browser(p)
                    await safe_goto(page, "https://www.airbnb.com")
                    await random_delay(3, 5)
                    listings_since_restart = 0
                    print("[*] ok continuing\n")

                data = await scrape_listing(page, url, city)
                if data:
                    writer.writerow(data)
                    f.flush()
                    if data['price_per_night'] != "N/A":
                        print(f"    [+] {city} - {data['price_per_night']} {data['currency']}")
                    else:
                        print(f"    [+] {city} - no price")
                    listings_since_restart += 1

                await random_delay()

                # take breaks so we dont get banned
                if (i + 1) % LONG_BREAK_EVERY == 0:
                    print(f"[*] Taking a break...")
                    await random_delay(LONG_BREAK_MIN, LONG_BREAK_MAX)

        await browser.close()

    print(f"[+] Done! saved to {OUTPUT_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
