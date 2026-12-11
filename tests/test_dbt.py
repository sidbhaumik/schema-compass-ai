"""dbt export: a model per target table, its sources, and tests from the data quality rules."""
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from schema_compass.api import create_app
from schema_compass.catalog import Table
from schema_compass.dbt import FOLDER, _plain, model_names, source_parts
from schema_compass.workspace import Workspace

try:
    import yaml
except ImportError:  # PyYAML only comes with the optional extras
    yaml = None

ROOT = Path(__file__).resolve().parents[1]
CSRF = {"X-Schema-Compass": "1"}
MODELS = f"{FOLDER}/models/schema_compass"


class UnitTests(unittest.TestCase):
    def test_source_parts(self):
        self.assertEqual(source_parts("SNOWFLAKE:SRC_DW.SALES.ORD_HDR"), ("src_dw_sales", "SRC_DW", "SALES", "ORD_HDR"))
        self.assertEqual(source_parts("sales.orders"), ("sales", None, "sales", "orders"))
        self.assertEqual(source_parts("orders"), ("default", None, None, "orders"))

    def test_model_names_disambiguate(self):
        a, b, c = Table("lumen.sales.returns"), Table("lumen.store.returns"), Table("lumen.sales.Orders-2")
        self.assertEqual(list(model_names([a, b, c]).values()), ["lumen_sales_returns", "lumen_store_returns", "orders_2"])

    def test_jinja_is_neutralized(self):
        self.assertEqual(_plain("{{ x }} {% if %} {# c #} {a}"), "{ { x }} { % if %} { # c #} {a}")


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Workspace(self.tmp.name)
        self.project = self.ws.seed_demo(ROOT / "samples")
        self.client = TestClient(create_app(self.ws), headers=CSRF)
        self.base = f"/api/projects/{self.project.id}"

    def tearDown(self):
        self.tmp.cleanup()

    def ok(self, response):
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def approve(self, column, source_column, table="returns", source_table="RTN_TXN"):
        self.ok(self.client.post(f"{self.base}/feedback", json=dict(
            reviewer="qa", target_table=table, target_column=column, source_table=source_table,
            source_column=source_column, decision="approved")))

    def rules(self, column, **rules):
        self.ok(self.client.put(f"{self.base}/quality-rules", json=dict(target_table="returns", target_column=column,
                                                                        author="ana", **rules)))

    def files(self, **params):
        response = self.ok(self.client.get(f"{self.base}/dbt.zip", params=params))
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        return response, {name: archive.read(name).decode() for name in archive.namelist()}

    def test_nothing_to_export(self):
        response = self.client.get(f"{self.base}/dbt.zip", params=dict(table="returns"))
        self.assertEqual(response.status_code, 409)
        self.assertIn("approve a mapping", response.json()["detail"])

    def test_table_model_sources_and_tests(self):
        for column, source in [("return_id", "RTN_ID"), ("order_id", "ORD_NBR"), ("return_reason", "RTN_RSN_CD"),
                               ("refund_amount", "RFND_AMT"), ("return_date", "RTN_DT")]:
            self.approve(column, source)
        self.ok(self.client.put(f"{self.base}/value-map", json=dict(
            target_table="returns", target_column="return_reason", author="ana", default_kind="value",
            default_value="Other", entries=[dict(source="DMG", target="Damaged"), dict(source="O'K", target="Fine")])))
        self.rules("return_id", required=True, unique=True)
        self.rules("return_reason", required=True, allowed=["Damaged", "Fine", "Other"], pattern="[A-Z][a-z]+",
                   max_length=20)
        self.rules("refund_amount", min="0", max="10000")
        self.rules("return_date", min="2016-01-01")
        self.ok(self.client.put(f"{self.base}/table-rules", json=dict(
            target_table="returns", driving_table="SRC_DW.SALES.RTN_TXN", driving_alias="r", author="ravi",
            joins=[dict(table="SRC_DW.SALES.ORD_HDR", alias="o", type="inner", on="o.ORD_NBR = r.ORD_NBR")],
            filters="r.RTN_DT >= '2016-01-01'", key_columns=["return_id"], dedup_order="r.RTN_DT DESC",
            grain="One returned line {{ not jinja }}", notes="")))

        response, files = self.files(table="returns")
        self.assertEqual(response.headers["content-disposition"], 'attachment; filename="dbt_returns.zip"')
        self.assertEqual(sorted(files), sorted(f"{FOLDER}/{p}" for p in (
            "README.md", "dbt_project.yml", "macros/schema_compass_tests.sql", "models/schema_compass/returns.sql",
            "models/schema_compass/schema.yml", "models/schema_compass/sources.yml")))
        sql = files[f"{MODELS}/returns.sql"]
        self.assertTrue(sql.startswith("{{ config(materialized='table') }}"))
        self.assertIn("FROM {{ source('src_dw_sales', 'RTN_TXN') }} AS r", sql)
        self.assertIn("INNER JOIN {{ source('src_dw_sales', 'ORD_HDR') }} AS o", sql)
        self.assertIn("WHEN 'O''K' THEN 'Fine'", sql)
        self.assertIn("QUALIFY ROW_NUMBER() OVER (PARTITION BY r.RTN_ID ORDER BY r.RTN_DT DESC) = 1", sql)
        self.assertIn("-- One row per: One returned line { { not jinja }}", sql)
        self.assertIn("-- TODO", sql)  # product_id and return_quantity aren't mapped

        schema = files[f"{MODELS}/schema.yml"]
        for expected in ('- name: "return_id"\n        description: "Return key."', "quote: true",
                         "- not_null\n          - unique",
                         "- accepted_values:\n              arguments:\n                values: [\"'Damaged'\", \"'Fine'\", \"'Other'\"]",
                         "- schema_compass_not_blank", 'pattern: "[A-Z][a-z]+"', "max_length: 20",
                         'min_value: "0"\n                max_value: "10000"', "min_value: \"DATE '2016-01-01'\"",
                         '- schema_compass_unique_key:\n          arguments:\n            columns: ["return_id"]'):
            self.assertIn(expected, schema)
        sources = files[f"{MODELS}/sources.yml"]
        self.assertIn('- name: src_dw_sales\n    database: "SRC_DW"\n    schema: "SALES"', sources)
        self.assertIn('- name: "ORD_HDR"', sources)
        self.assertIn("{% test schema_compass_pattern", files[f"{FOLDER}/macros/schema_compass_tests.sql"])
        if yaml:
            parsed = yaml.safe_load(schema)["models"][0]
            self.assertEqual(parsed["name"], "returns")
            reason = next(c for c in parsed["columns"] if c["name"] == "return_reason")
            self.assertEqual(reason["data_tests"][2]["accepted_values"]["arguments"]["quote"], False)
            self.assertEqual(len(yaml.safe_load(sources)["sources"][0]["tables"]), 2)

    def test_project_export_lists_tables_left_out(self):
        self.approve("return_id", "RTN_ID")
        self.approve("order_id", "ORD_NBR", table="lumen.sales.orders", source_table="ORD_HDR")
        response, files = self.files()
        self.assertEqual(response.headers["content-disposition"], 'attachment; filename="dbt_project.zip"')
        self.assertEqual(response.headers["x-models"], "2")
        left = int(response.headers["x-left-out"])
        self.assertGreater(left, 0)
        self.assertIn(f"{MODELS}/orders.sql", files)
        readme = files[f"{FOLDER}/README.md"]
        self.assertIn("## Tables left out", readme)
        self.assertEqual(readme.split("## Tables left out")[1].count("\n- "), left)


if __name__ == "__main__":
    unittest.main()
