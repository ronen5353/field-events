"""Dev/ops commands.

    uv run python -m app.cli init      # local dev: create database (if missing) + migrations + demo users
    uv run python -m app.cli migrate   # hosted (Azure SQL): migrations + demo users, NEVER creates a database
    uv run python -m app.cli seed      # demo users only

`migrate` exists because on Azure SQL a CREATE DATABASE from master creates a new (billable) database;
the hosted database is created once in the portal, and the app only migrates it.
"""

import sys

from sqlalchemy import create_engine, select, text

from app.config import get_settings
from app.domain.enums import Role
from app.infrastructure.db.orm import UserRow
from app.infrastructure.db.session import build_engine, build_session_factory
from app.infrastructure.security import hash_password

# Demo accounts. Local defaults are documented in the README; a hosted deployment overrides the
# passwords with DEMO_PASSWORD_DISPATCHER / DEMO_PASSWORD_TECHNICIAN so the public README does not
# reveal them. A real deployment provisions users through the identity provider instead.
DEMO_USERS = [
    ("dispatcher", "Dana Dispatcher", Role.DISPATCHER),
    ("tech1", "Tom Technician", Role.TECHNICIAN),
    ("tech2", "Tali Technician", Role.TECHNICIAN),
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
    s = get_settings()
    passwords = {
        Role.DISPATCHER: s.demo_password_dispatcher.get_secret_value(),
        Role.TECHNICIAN: s.demo_password_technician.get_secret_value(),
    }
    session_factory = build_session_factory(build_engine(s))
    with session_factory() as session:
        for username, name, role in DEMO_USERS:
            if session.scalar(select(UserRow).where(UserRow.username == username)) is None:
                session.add(UserRow(username=username, display_name=name, role=role.value,
                                    password_hash=hash_password(passwords[role])))
                print(f"seeded user {username} ({role.value})")
        session.commit()


def main(argv: list[str]) -> None:
    cmd = argv[1] if len(argv) > 1 else "init"
    if cmd == "init":
        create_database()
        migrate()
        seed()
    elif cmd == "migrate":
        migrate()
        seed()
    elif cmd == "seed":
        seed()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
