import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from sync_unloaded_companies import (
    RegistryCompanySource,
    UnloadedCompanyRepository,
    UnloadedCompanySync,
)
from web.services import UnloadedCompanyService


class FakeRepository:
    def __init__(self, loaded_names):
        self.loaded_names = loaded_names
        self.replaced_with = None

    def loaded_company_names(self):
        return self.loaded_names

    def replace_all(self, companies):
        self.replaced_with = list(companies)
        return len(self.replaced_with)


class FakeCursor:
    def __init__(self):
        self.operations = []

    def execute(self, statement):
        self.operations.append(("execute", statement))

    def executemany(self, statement, rows):
        self.operations.append(("executemany", statement, rows))

    def close(self):
        pass


class FakeConnection:
    def __init__(self):
        self.cursor_instance = FakeCursor()
        self.committed = False
        self.closed = False

    def cursor(self):
        return self.cursor_instance

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def close(self):
        self.closed = True


class FakeMySQLStore:
    schema = "jobsearch"

    def __init__(self, connection):
        self.connection = connection

    def _connect(self, schema):
        return self.connection


class FakeUnloadedCompanyDatabase:
    def list_unloaded_companies(self):
        return [{"name": "Beta", "career_url": "https://beta.example"}]


class UnloadedCompanySyncTests(unittest.TestCase):
    def test_sync_excludes_loaded_names_case_insensitively(self):
        with TemporaryDirectory() as directory:
            registry_path = Path(directory) / "companies_registry.json"
            registry_path.write_text(json.dumps({"companies": [
                {"name": "Alpha", "career_url": "https://alpha.example/jobs"},
                {"name": "BETA", "career_url": "https://beta.example/jobs"},
            ]}), encoding="utf-8")
            repository = FakeRepository({"alpha"})

            registry_count, unloaded_count = UnloadedCompanySync(
                RegistryCompanySource(registry_path), repository
            ).run()

        self.assertEqual((registry_count, unloaded_count), (2, 1))
        self.assertEqual(repository.replaced_with[0].name, "BETA")

    def test_replace_all_deletes_before_inserting_current_rows(self):
        connection = FakeConnection()
        repository = UnloadedCompanyRepository(FakeMySQLStore(connection))
        count = repository.replace_all([
            type("Candidate", (), {"name": "Alpha", "career_url": "https://alpha.example"})(),
        ])

        self.assertEqual(count, 1)
        self.assertTrue(connection.committed)
        self.assertTrue(connection.closed)
        self.assertEqual(connection.cursor_instance.operations[0], (
            "execute", "DELETE FROM unloaded_companies"
        ))
        self.assertEqual(connection.cursor_instance.operations[1][0], "executemany")

    def test_dashboard_service_returns_companies_and_total(self):
        payload = UnloadedCompanyService(
            FakeUnloadedCompanyDatabase(), Path("companies_registry.json")
        ).list_companies()

        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["companies"][0]["name"], "Beta")


if __name__ == "__main__":
    unittest.main()
