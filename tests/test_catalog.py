import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from platformforge.catalog import load_catalog
from platformforge.main import CATALOG_PATH, create_app


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "services.json"
        self.records = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))

    def write_catalog(self):
        self.path.write_text(json.dumps(self.records), encoding="utf-8")

    def test_catalog_is_sorted_by_slug(self):
        self.records.reverse()
        self.write_catalog()
        self.assertEqual(list(load_catalog(self.path)), ["inventory-api", "platform-catalog"])

    def test_duplicate_slug_fails(self):
        self.records.append(self.records[0])
        self.write_catalog()
        with self.assertRaisesRegex(ValueError, "duplicate service slugs"):
            load_catalog(self.path)

    def test_invalid_records_fail(self):
        for updates in (
            {"slug": "Bad/Slug"},
            {"owner": 42},
            {"name": "  "},
            {"lifecycle": "unknown"},
            {"unexpected": True},
        ):
            with self.subTest(updates=updates):
                original = self.records[0]
                self.records[0] = original | updates
                self.write_catalog()
                with self.assertRaises(ValidationError):
                    load_catalog(self.path)
                self.records[0] = original


class LifespanTests(unittest.IsolatedAsyncioTestCase):
    async def test_catalog_is_available_only_during_lifespan(self):
        app = create_app()
        self.assertIsNone(app.state.catalog)
        async with app.router.lifespan_context(app):
            self.assertIn("platform-catalog", app.state.catalog)
        self.assertIsNone(app.state.catalog)

    async def test_invalid_catalog_prevents_startup(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "services.json"
            path.write_text("invalid JSON", encoding="utf-8")
            app = create_app(path)
            with self.assertRaises(ValidationError):
                async with app.router.lifespan_context(app):
                    self.fail("Application started with invalid JSON")
            self.assertIsNone(app.state.catalog)
