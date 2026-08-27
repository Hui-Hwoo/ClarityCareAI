import logging
import os
import random
import time

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("matcher")

API_BASE = os.environ.get("API_BASE", "http://api:8000")
INTERVAL = float(os.environ.get("INTERVAL", "2"))

# A single fallback is routine; a sustained run of them is an outage. Alert on the rate,
# which is the signal that was missing when the catalog was empty all night.
WINDOW = int(os.environ.get("FALLBACK_WINDOW", "20"))
ALERT_RATE = float(os.environ.get("FALLBACK_ALERT_RATE", "0.5"))

CODES = [
    "27669-8462-80",
    "34241-7559-10",
    "85132-6269-49",
    "66216-8050-55",
    "26432-4366-29",
    "96139-6213-50",
    "69364-5896-89",
    "18550-4652-69",
    "63093-3014-49",
    "77929-1129-26",
    "23548-5360-17",
    "72814-8593-93",
    "49341-6871-54",
    "52526-1371-18",
    "31279-2717-91",
    "94454-1801-35",
    "74320-3126-87",
    "67663-7951-67",
    "70273-4612-90",
    "68097-4341-94",
    "57519-4724-50",
    "38025-3520-44",
    "61825-9447-87",
    "66488-6429-16",
    "66927-9169-11",
    "86784-2649-90",
    "93589-9585-61",
    "49696-9201-26",
    "66604-5631-85",
    "46836-1178-97",
    "56328-8010-96",
    "45061-7366-76",
    "24659-4291-26",
    "97481-8499-38",
    "66374-7698-97",
    "90083-9476-95",
    "57455-3580-93",
    "77151-2650-52",
    "38607-4157-48",
    "89532-4283-12",
]


def match_once(stats):
    """Look up one code.

    The three outcomes are logged differently on purpose. A catalog that cannot be
    reached is an error; a code with no guideline is normal. Reporting both at INFO with
    the same wording is what made an eight-hour outage look like ordinary traffic.
    """
    code = random.choice(CODES)
    stats["lookups"] += 1

    try:
        resp = requests.get(
            f"{API_BASE}/guidelines/candidates", params={"code": code}, timeout=10
        )
        resp.raise_for_status()
        candidates = resp.json().get("candidates", [])
    except requests.RequestException as exc:
        stats["errors"] += 1
        stats["fallbacks"] += 1
        log.error(
            "catalog lookup failed for code %s (%s), using fallback",
            code,
            f"{type(exc).__name__}: {exc}",
        )
        return
    except ValueError as exc:
        stats["errors"] += 1
        stats["fallbacks"] += 1
        log.error("catalog returned an unreadable response for code %s: %s", code, exc)
        return

    if candidates:
        pick = candidates[0]
        log.info("matched guideline %s for code %s", pick["name"], code)
    else:
        stats["fallbacks"] += 1
        log.info("no guideline for code %s, using fallback", code)


def report(stats):
    rate = stats["fallbacks"] / stats["lookups"]
    log.log(
        logging.WARNING if rate >= ALERT_RATE else logging.INFO,
        "fallback rate %.0f%% over last %d lookups (%d lookup errors)",
        rate * 100,
        stats["lookups"],
        stats["errors"],
    )


def main():
    log.info("matcher starting against %s", API_BASE)
    stats = {"lookups": 0, "fallbacks": 0, "errors": 0}
    while True:
        match_once(stats)
        if stats["lookups"] >= WINDOW:
            report(stats)
            stats = {"lookups": 0, "fallbacks": 0, "errors": 0}
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
