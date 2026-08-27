import logging
import os
import random
import time

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("matcher")

API_BASE = os.environ.get("API_BASE", "http://api:8000")
INTERVAL = float(os.environ.get("INTERVAL", "2"))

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


def match_once():
    code = random.choice(CODES)
    try:
        resp = requests.get(
            f"{API_BASE}/guidelines/candidates", params={"code": code}, timeout=10
        )
        candidates = resp.json().get("candidates", [])
    except Exception:
        log.info("candidate lookup unavailable for code %s, using fallback", code)
        return

    if candidates:
        pick = candidates[0]
        log.info("matched guideline %s for code %s", pick["name"], code)
    else:
        log.info("no guideline for code %s, using fallback", code)


def main():
    log.info("matcher starting against %s", API_BASE)
    while True:
        match_once()
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
