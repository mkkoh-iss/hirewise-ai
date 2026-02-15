#!/usr/bin/env python3
"""Create a local admin account for operational bootstrap."""
from __future__ import annotations

import argparse
import getpass
import os
import sqlite3
import sys
from pathlib import Path

from services.orchestrator import db as orchestrator_db
from services.orchestrator.auth import (
    AuthValidationError,
    hash_password,
    normalize_email,
    validate_password_strength,
)


def _read_int_env(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        return int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer.") from exc


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create an ADMIN account in the orchestrator database.")
    parser.add_argument("--email", required=True, help="Admin email address")
    parser.add_argument(
        "--password",
        default=None,
        help="Admin password (omit to prompt securely)",
    )
    parser.add_argument(
        "--db-path",
        default=None,
        help="Optional SQLite DB path override (defaults to ORCHESTRATOR_DB_PATH)",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    raw_password = args.password or getpass.getpass("Admin password: ")
    min_password_length = max(8, _read_int_env("AUTH_PASSWORD_MIN_LENGTH", 12))
    hash_iterations = max(100000, _read_int_env("AUTH_PASSWORD_HASH_ITERATIONS", 390000))

    if args.db_path:
        orchestrator_db.DB_PATH = Path(args.db_path)

    try:
        email = normalize_email(args.email)
        password = validate_password_strength(
            raw_password,
            min_length=min_password_length,
        )
    except AuthValidationError as exc:
        print(f"Input validation failed: {exc}", file=sys.stderr)
        return 2

    digest = hash_password(password, iterations=hash_iterations)
    orchestrator_db.init_db()

    try:
        user = orchestrator_db.create_user(
            email=email,
            role="ADMIN",
            password_hash=digest.digest,
            password_salt=digest.salt,
        )
    except sqlite3.IntegrityError:
        print("Admin user already exists for this email.", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Failed to create admin user: {exc}", file=sys.stderr)
        return 2

    print(f"Created admin user id={user['id']} email={user['email']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
