"""python -m chatwatch.migrate — apply pending SQL migrations.

Uses DIRECT_URL (Supabase's session pooler) when set: migrations need a real
session, which the transaction pooler in DATABASE_URL does not give.
"""

import logging
import os

from .config import Settings
from .db import migrate


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    url = os.environ.get("DIRECT_URL", "").strip() or Settings.from_env().database_url
    applied = migrate(url)
    print("applied: " + (", ".join(applied) if applied else "nothing (up to date)"))


if __name__ == "__main__":
    main()
