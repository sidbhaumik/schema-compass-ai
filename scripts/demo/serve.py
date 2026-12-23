"""Serves the app for the walkthrough recording, with a stand-in for the Databricks warehouse.

The sample's target tables don't exist anywhere, so data checks need something to read. This runs the query the
app wrote, unchanged apart from the table name, on made-up rows in an in-memory SQLite table: the counts on
screen are computed, not typed in. Only for recording; the real app always checks a Databricks SQL warehouse.
"""
import argparse
import sqlite3
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import uvicorn  # noqa: E402

from schema_compass.api import create_app  # noqa: E402
from schema_compass.checks import CheckConfig, CheckError  # noqa: E402
from schema_compass.workspace import Workspace  # noqa: E402

TABLE = "`lumen`.`sales`.`returns`"
ROWS = 184_220
OVER_LIMIT = 212  # refunds above the 10,000 rule


class StandInWarehouse:
    def __init__(self):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute("CREATE TABLE returns (return_id INTEGER, refund_amount NUMERIC)")
        self.db.executemany("INSERT INTO returns VALUES (?, ?)",
                            ((i, 10_000 + i if i <= OVER_LIMIT else (i * 37 % 489_900) / 100) for i in range(1, ROWS + 1)))

    def run(self, sql, token=None):
        if TABLE not in sql:
            raise CheckError("The recording only has rows for lumen.sales.returns.")
        with self.lock:
            cursor = self.db.execute(sql.replace(TABLE, "returns"))
            return dict(zip([c[0] for c in cursor.description], cursor.fetchone()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    app = create_app(Workspace(args.home), checks=CheckConfig(warehouse_id="recording"), check_runner=StandInWarehouse())
    uvicorn.run(app, host="127.0.0.1", port=args.port, server_header=False)
