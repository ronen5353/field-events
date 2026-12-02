"""Dev/ops commands.

    uv run python -m app.cli init     # create database (if missing) + run migrations + seed demo users
    uv run python -m app.cli seed     # seed demo users only
"""

import sys

from sqlalchemy import create_engine, select, text

from app.config import get_settings
from app.domain.enums import Role
from app.infrastructure.db.orm import UserRow
from app.infrastructure.db.session import build_engine, build_session_factory
from app.infrastructure.security import hash_password

# DEV ONLY demo accounts - documented in README. A real deployment provisions users via the IdP.
DEMO_USERS = [
    ("dispatcher", "Dana Dispatcher", Role.DISPATCHER, "Dispatch123!"),
    ("tech1", "Tom Technician", Role.TECHNICIAN, "Tech123!"),
    ("tech2", "Tali Technician", Role.TECHNICIAN, "Tech123!"),
]


def create_database() -> None:
    s = get_settings()
    engine = create_engine(s.database_url(database="master"), isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        exists = conn.scalar(text("SELECT DB_ID(:n)"), {"n": s.db_name})
        if exists is None:
            # identifier cannot be a bind parameter; db_name comes from our own config, quoted with [] anyway
            conn.execute(text(f"CREATE DATABASE [{s.db_name.replace(']', ']]')}]"))
            print(f"created database {s.db_name}")
        else:
            print(f"database {s.db_name} already exists")
    engine.dispose()


def migrate() -> None:
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config("alembic.ini"), "head")
    print("migrations applied")


def seed() -> None:
    session_factory = build_session_factory(build_engine(get_settings()))
    with session_factory() as s:
        for username, name, role, password in DEMO_USERS:
            if s.scalar(select(UserRow).where(UserRow.username == username)) is None:
                s.add(UserRow(username=username, display_name=name, role=role.value,
                              password_hash=hash_password(password)))
                print(f"seeded user {username} ({role.value})")
        s.commit()


def main(argv: list[str]) -> None:
    cmd = argv[1] if len(argv) > 1 else "init"
    if cmd == "init":
        create_database()
        migrate()
        seed()
    elif cmd == "seed":
        seed()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
