"""Serves the app for the walkthrough recording, with a stand-in for the Databricks warehouse.

The sample's target tables don't exist anywhere, so data checks need something to read. This runs the query the
app wrote, unchanged apart from the table name, on made-up rows in an in-memory SQLite table: the counts on
screen are computed, not typed in. For the Unity Catalog import it lists the sample's own target tables, plus one
the project doesn't have yet; the second time the columns are read, one data type has changed. Only for recording;
the real app always uses a Databricks SQL warehouse.
"""
import argparse
import csv
import sqlite3
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402

from schema_compass.api import create_app  # noqa: E402
from schema_compass.checks import CheckConfig, CheckError  # noqa: E402
from schema_compass.workspace import Workspace  # noqa: E402

TABLE = "`lumen`.`sales`.`returns`"
ROWS = 184_220
OVER_LIMIT = 212  # refunds above the 10,000 rule
CATALOG = "lumen"
NEW_TABLE = [("note_id", "bigint", "Note key."), ("order_id", "bigint", "Order the note is about."),
             ("note_text", "string", "What the customer or store wrote."), ("created_at", "timestamp", "When it was written.")]


def catalog_rows() -> list[dict]:
    """The sample's Databricks target columns as information_schema returns them: no business names, lower-case types."""
    with open(ROOT / "samples/retail-acquisition/target_metadata.csv", newline="", encoding="utf-8") as handle:
        rows = [dict(r, TABLE_LOGICAL_NAME=None, COLUMN_LOGICAL_NAME=None, COLUMN_DATATYPE=r["COLUMN_DATATYPE"].lower())
                for r in csv.DictReader(handle) if r["PLATFORM"] == "DATABRICKS"]
    return rows + [dict(rows[0], TABLE_PHYSICAL_NAME=f"{CATALOG}.sales.order_notes", TABLE_DESCRIPTION="Notes on an order.",
                        COLUMN_PHYSICAL_NAME=n, COLUMN_DATATYPE=t, COLUMN_DESCRIPTION=d) for n, t, d in NEW_TABLE]


class StandInWarehouse:
    def __init__(self):
        self.lock = threading.Lock()
        self.columns, self.reads = catalog_rows(), 0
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

    def query(self, sql, token=None, max_rows=10_000, what="check"):
        if sql == "SHOW CATALOGS":
            return [dict(catalog=CATALOG), dict(catalog=f"{CATALOG}_dev")]
        if f"`{CATALOG}`" not in sql:
            return []
        tables = sorted({r["TABLE_PHYSICAL_NAME"] for r in self.columns})
        schemas = sorted({t.split(".")[1] for t in tables})
        if "GROUP BY table_schema" in sql:
            return [dict(name=s, tables=sum(t.split(".")[1] == s for t in tables)) for s in schemas]
        chosen = lambda table: f"'{table.split('.')[1]}'" in sql
        if "information_schema.columns" not in sql:
            return [dict(name=t) for t in tables if chosen(t)]
        self.reads += 1
        rows = [dict(r) for r in self.columns if chosen(r["TABLE_PHYSICAL_NAME"])]
        for r in rows:
            if self.reads > 1 and r["TABLE_PHYSICAL_NAME"].endswith(".returns") and r["COLUMN_PHYSICAL_NAME"] == "refund_amount":
                r["COLUMN_DATATYPE"] = "decimal(14,2)"
        return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    app = create_app(Workspace(args.home), checks=CheckConfig(warehouse_id="recording"), check_runner=StandInWarehouse())
    uvicorn.run(app, host="127.0.0.1", port=args.port, server_header=False)
