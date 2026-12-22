"""Regional Boreen settings and launch helpers."""

# Keep each edition's URL and regional prompt context together.
REGIONS = {
    "england": {
        "name": "England",
        "url": "https://boreen.co.uk/",
    },
    "wales": {
        "name": "Wales",
        "url": "https://wales.boreen.ie/",
    },
    "scotland": {
        "name": "Scotland",
        "url": "https://boreen.scot/",
    },
    "ireland": {
        "name": "Ireland",
        "url": "https://boreen.ie/",
    },
    "usa": {
        "name": "USA",
        "url": "https://us.boreen.ie/",
    },
}


def run_region(region_key: str, private_session: bool = False) -> None:
    """Launch the selected regional edition."""
    # Import the browser workflow only when a live edition is launched. The
    # archive scraper can reuse REGIONS without loading Playwright or OpenAI.
    from browser import run_journey

    # Look up the selected region's configuration.
    config = REGIONS[region_key]

    # Start the shared browser workflow with regional context.
    run_journey(
        boreen_url=config["url"],
        region=config["name"],
        private_session=private_session,
        profile_name=region_key,
    )
