"""The Alembic migration builds exactly the schema the models describe."""
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from flask_migrate import upgrade
from sqlalchemy import text

from balseva import create_app
from balseva.extensions import db
from tests.conftest import TEST_DATABASE_URL


def test_migrations_match_models(tmp_path):
    uri = TEST_DATABASE_URL or f"sqlite:///{tmp_path / 'm.db'}"
    app = create_app({"TESTING": True, "SECRET_KEY": "t", "SQLALCHEMY_DATABASE_URI": uri})
    with app.app_context():
        if TEST_DATABASE_URL:  # start from an empty database, as production does
            db.drop_all()
            with db.engine.begin() as conn:
                conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        upgrade()
        with db.engine.connect() as conn:
            ctx = MigrationContext.configure(conn, opts={"compare_type": False, "render_as_batch": True})
            diff = compare_metadata(ctx, db.metadata)
        assert diff == []
        if TEST_DATABASE_URL:
            db.drop_all()
            with db.engine.begin() as conn:
                conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
            db.engine.dispose()
