from contextlib import closing
import sqlite3
from pathlib import Path

from app.models.lease import Lease


class SQLiteDemoLeases:
    """Synthetic records only. This repository is not a production account store."""

    def __init__(self, path: Path):
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            with db:
                db.execute('CREATE TABLE IF NOT EXISTS demo_leases '
                           '(reference TEXT PRIMARY KEY, balance_minor_units INTEGER NOT NULL)')
                db.execute('INSERT OR IGNORE INTO demo_leases VALUES (?, ?)', ('DEMO-001', 12500000))

    def get(self, reference: str) -> Lease | None:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT reference, balance_minor_units FROM demo_leases '
                             'WHERE reference = ?', (reference,)).fetchone()
        return Lease(*row) if row else None
