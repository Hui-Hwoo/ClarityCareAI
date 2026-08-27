"""Restore the catalog to the known good snapshot."""

import json
import os
import time

from sqlalchemy import create_engine, text

HERE = os.path.dirname(os.path.abspath(__file__))
SNAPSHOT = os.path.join(HERE, "seed_guidelines.json")
MATCH_LOG = os.path.join(HERE, "seed_match_log.json")

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+psycopg2://guidelines:guidelines@localhost:55432/guidelines",
)


def main():
    start = time.time()
    with open(SNAPSHOT) as f:
        rows = json.load(f)
    with open(MATCH_LOG) as f:
        matches = json.load(f)

    engine = create_engine(DATABASE_URL)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE guideline, match_log RESTART IDENTITY"))
        conn.execute(
            text(
                "INSERT INTO guideline (uuid, name, procedure_codes, content, is_archived) "
                "VALUES (:uuid, :name, :procedure_codes, :content, :is_archived)"
            ),
            rows,
        )
        conn.execute(
            text(
                "INSERT INTO match_log (guideline_uuid, code, matched_at) "
                "VALUES (:guideline_uuid, :code, now() - make_interval(mins => :minutes_ago))"
            ),
            matches,
        )
        n = conn.execute(text("SELECT count(*) FROM guideline")).scalar()
        m = conn.execute(text("SELECT count(*) FROM match_log")).scalar()

    print(f"restored {n} guidelines and {m} match log rows in {time.time() - start:.1f}s")


if __name__ == "__main__":
    main()
