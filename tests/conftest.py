from __future__ import annotations

import sys
from pathlib import Path

import pytest
from libraryassembler import AppConfig, create_app
from libraryassembler.database import init_db

# Ensure the src directory is importable when the package is not installed.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = PROJECT_ROOT / "src"
if str(SRC_PATH) not in sys.path:
    sys.path.insert(0, str(SRC_PATH))

@pytest.fixture
def app(tmp_path):
    """Provides a Flask app with an initialized test database."""
    db_path = tmp_path / "test.db"
    config = AppConfig(
        database_url=f"sqlite:///{db_path}",
        testing=True,
        sql_echo=False,
        secret_key="test-secret",
    )
    app = create_app(config)
    
    with app.app_context():
        init_db()
        yield app

@pytest.fixture
def client(app):
    """Provides a Flask test client."""
    return app.test_client()

@pytest.fixture
def runner(app):
    """Provides a Flask test CLI runner."""
    return app.test_cli_runner()
