"""python -m chatwatch.migrate — apply pending SQL migrations."""

import logging

from .config import Settings
from .db import migrate


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    applied = migrate(Settings.from_env().database_url)
    print("applied: " + (", ".join(applied) if applied else "nothing (up to date)"))


if __name__ == "__main__":
    main()
