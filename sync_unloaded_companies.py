"""Refresh the MySQL list of registry companies that have no persisted jobs."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Iterable

from Argus.mysql_store import MySQLStore


DEFAULT_REGISTRY_PATH = Path("companies_registry.json")


@dataclass(frozen=True)
class CompanyCandidate:
    """A registry company retained for manual follow-up."""

    name: str
    career_url: str

    @property
    def normalized_name(self) -> str:
        """Match the case-insensitive name identity used by ``companies``."""
        return self.name.strip().casefold()


class RegistryCompanySource:
    """Reads the complete candidate set from the local company registry."""

    def __init__(self, registry_path: Path = DEFAULT_REGISTRY_PATH):
        self.registry_path = registry_path

    def load(self) -> list[CompanyCandidate]:
        """Return one valid candidate per normalized company name."""
        with self.registry_path.open(encoding="utf-8") as registry_file:
            data = json.load(registry_file)

        candidates: dict[str, CompanyCandidate] = {}
        for entry in data.get("companies", []):
            name = str(entry.get("name", "")).strip()
            career_url = str(entry.get("career_url", "")).strip()
            if not name or not career_url:
                continue
            candidate = CompanyCandidate(name=name, career_url=career_url)
            candidates[candidate.normalized_name] = candidate
        return sorted(candidates.values(), key=lambda candidate: candidate.normalized_name)


class UnloadedCompanyRepository:
    """Replaces the MySQL manual-follow-up table in one database transaction."""

    def __init__(self, mysql_store: MySQLStore):
        self.mysql_store = mysql_store

    def loaded_company_names(self) -> set[str]:
        """Read company names already persisted by the crawler."""
        connection = self.mysql_store._connect(self.mysql_store.schema)
        try:
            cursor = connection.cursor()
            cursor.execute("SELECT name FROM companies")
            names = {str(row[0]).strip().casefold() for row in cursor.fetchall()}
            cursor.close()
            return names
        finally:
            connection.close()

    def replace_all(self, companies: Iterable[CompanyCandidate]) -> int:
        """Replace stale rows while preserving application state by company name."""
        connection = self.mysql_store._connect(self.mysql_store.schema)
        try:
            cursor = connection.cursor()
            # Preserve the dashboard-owned flag for companies that remain in
            # the refreshed list. Removed companies still disappear entirely.
            cursor.execute("SELECT name, applied FROM unloaded_companies")
            previous_applied = {
                str(name).strip().casefold(): bool(applied)
                for name, applied in cursor.fetchall()
            }
            rows = [
                (company.name, company.career_url,
                 previous_applied.get(company.normalized_name, False))
                for company in companies
            ]
            # A full refresh removes companies loaded by batches since the prior run.
            cursor.execute("DELETE FROM unloaded_companies")
            if rows:
                cursor.executemany(
                    "INSERT INTO unloaded_companies (name, career_url, applied) "
                    "VALUES (%s, %s, %s)",
                    rows,
                )
            connection.commit()
            cursor.close()
            return len(rows)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()


class UnloadedCompanySync:
    """Coordinates registry comparison and replacement of the follow-up table."""

    def __init__(self, source: RegistryCompanySource, repository: UnloadedCompanyRepository):
        self.source = source
        self.repository = repository

    def run(self) -> tuple[int, int]:
        """Return the registry and unloaded-company counts after a refresh."""
        registry_companies = self.source.load()
        loaded_names = self.repository.loaded_company_names()
        unloaded = [
            company
            for company in registry_companies
            if company.normalized_name not in loaded_names
        ]
        inserted = self.repository.replace_all(unloaded)
        return len(registry_companies), inserted


def main() -> None:
    """Run the refresh using the repository's standard MySQL configuration."""
    sync = UnloadedCompanySync(
        RegistryCompanySource(),
        UnloadedCompanyRepository(MySQLStore()),
    )
    registry_count, unloaded_count = sync.run()
    print(
        "Refreshed unloaded_companies: "
        f"{unloaded_count} of {registry_count} registry companies have not been loaded."
    )


if __name__ == "__main__":
    main()
