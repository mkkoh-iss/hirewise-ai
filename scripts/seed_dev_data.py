#!/usr/bin/env python3
"""Seed deterministic local development data into orchestrator.db."""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.orchestrator import db as orchestrator_db
from services.orchestrator.auth import AuthValidationError, hash_password, normalize_email, validate_password_strength
from shared.schemas import ApplicationMode, ApplicationStatus


DEFAULT_ADMIN_EMAIL = "local.admin@hirewise.local"
DEFAULT_CANDIDATE_EMAILS = (
    "local.candidate.one@hirewise.local",
    "local.candidate.two@hirewise.local",
)
DEFAULT_SEED_PASSWORD = "LocalSeedPassword!123"


def _read_int_env(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        return int(raw_value)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer.") from exc


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seed deterministic local data into orchestrator.db")
    parser.add_argument(
        "--db-path",
        default=None,
        help="Optional SQLite DB path override (defaults to ORCHESTRATOR_DB_PATH).",
    )
    parser.add_argument(
        "--admin-email",
        default=DEFAULT_ADMIN_EMAIL,
        help="Admin user email for seeded ownership.",
    )
    parser.add_argument(
        "--password",
        default=os.getenv("HIREWISE_SEED_PASSWORD", DEFAULT_SEED_PASSWORD),
        help="Password used for seeded users (must satisfy auth policy).",
    )
    return parser.parse_args()


def _ensure_user(email: str, role: str, password: str, *, hash_iterations: int) -> tuple[dict, bool]:
    existing = orchestrator_db.get_user_by_email(email)
    if existing is not None:
        return existing, False

    digest = hash_password(password, iterations=hash_iterations)
    user = orchestrator_db.create_user(
        email=email,
        role=role,
        password_hash=digest.digest,
        password_salt=digest.salt,
    )
    return user, True


def _ensure_candidate_record(candidate_id: str, resume_text: str) -> tuple[dict, bool]:
    existing = orchestrator_db.get_candidate(candidate_id, include_archived=True)
    if existing is not None:
        return existing, False
    created = orchestrator_db.create_candidate(candidate_id, "text", resume_text)
    return created, True


def _ensure_job(
    *,
    title: str,
    description: str,
    mandatory_skills: list[str],
    preferred_skills: list[str],
    created_by_user_id: int,
) -> tuple[dict, bool]:
    existing_jobs = orchestrator_db.list_jobs(include_archived=True)
    for job in existing_jobs:
        if str(job.get("title")) == title:
            return job, False
    structured_requirements = {
        "mandatory_skills": mandatory_skills,
        "preferred_skills": preferred_skills,
        "experience_level": "mid-level",
    }
    created = orchestrator_db.create_job(
        title=title,
        description=description,
        mandatory_skills=mandatory_skills,
        preferred_skills=preferred_skills,
        structured_requirements=structured_requirements,
        created_by_user_id=created_by_user_id,
    )
    return created, True


def _ensure_application(candidate_id: str, job_id: int, mode: str, status: str) -> bool:
    existing = orchestrator_db.get_application_by_candidate_job(candidate_id, job_id)
    if existing is not None:
        return False
    orchestrator_db.create_application(
        candidate_id=candidate_id,
        job_id=job_id,
        mode=mode,
        status=status,
    )
    return True


def main() -> int:
    args = _parse_args()
    if args.db_path:
        orchestrator_db.DB_PATH = Path(args.db_path)

    min_password_length = max(8, _read_int_env("AUTH_PASSWORD_MIN_LENGTH", 12))
    hash_iterations = max(100000, _read_int_env("AUTH_PASSWORD_HASH_ITERATIONS", 390000))

    try:
        admin_email = normalize_email(args.admin_email)
        password = validate_password_strength(args.password, min_length=min_password_length)
        candidate_emails = [normalize_email(value) for value in DEFAULT_CANDIDATE_EMAILS]
    except AuthValidationError as exc:
        raise SystemExit(f"Input validation failed: {exc}") from exc

    orchestrator_db.init_db()

    created_counts = {
        "users": 0,
        "candidates": 0,
        "jobs": 0,
        "applications": 0,
        "resume_pool_entries": 0,
    }

    admin_user, created = _ensure_user(
        admin_email,
        "ADMIN",
        password,
        hash_iterations=hash_iterations,
    )
    created_counts["users"] += int(created)

    candidate_users: list[tuple[str, dict]] = []
    for idx, email in enumerate(candidate_emails, start=1):
        user, user_created = _ensure_user(
            email,
            "CANDIDATE",
            password,
            hash_iterations=hash_iterations,
        )
        created_counts["users"] += int(user_created)
        candidate_users.append((f"cand_demo_{idx:03d}", user))

    candidate_resume_payloads = {
        "cand_demo_001": (
            "Python backend engineer with FastAPI, SQL, and production incident response experience."
        ),
        "cand_demo_002": (
            "Data engineer with ETL pipelines, Spark, and analytics platform implementation experience."
        ),
    }

    for candidate_id, _user in candidate_users:
        resume_text = candidate_resume_payloads[candidate_id]
        _candidate, candidate_created = _ensure_candidate_record(candidate_id, resume_text)
        created_counts["candidates"] += int(candidate_created)
        orchestrator_db.upsert_resume_pool_entry(candidate_id, resume_text, "AVAILABLE")
        created_counts["resume_pool_entries"] += 1

    jobs_to_seed = [
        {
            "title": "Backend Engineer",
            "description": "Build and operate backend APIs for hiring workflows.",
            "mandatory_skills": ["Python", "FastAPI", "SQL"],
            "preferred_skills": ["Docker", "Redis", "Observability"],
        },
        {
            "title": "Data Platform Engineer",
            "description": "Design data pipelines and batch/stream processing for recruiting analytics.",
            "mandatory_skills": ["Python", "ETL", "SQL"],
            "preferred_skills": ["Spark", "Airflow", "Data Modeling"],
        },
    ]

    seeded_jobs: list[dict] = []
    for payload in jobs_to_seed:
        job, created_job = _ensure_job(
            title=payload["title"],
            description=payload["description"],
            mandatory_skills=payload["mandatory_skills"],
            preferred_skills=payload["preferred_skills"],
            created_by_user_id=int(admin_user["id"]),
        )
        seeded_jobs.append(job)
        created_counts["jobs"] += int(created_job)

    try:
        created_counts["applications"] += int(
            _ensure_application(
                "cand_demo_001",
                int(seeded_jobs[0]["id"]),
                ApplicationMode.MANUAL.value,
                ApplicationStatus.SUBMITTED.value,
            )
        )
        created_counts["applications"] += int(
            _ensure_application(
                "cand_demo_002",
                int(seeded_jobs[1]["id"]),
                ApplicationMode.MANUAL.value,
                ApplicationStatus.SUBMITTED.value,
            )
        )
    except sqlite3.IntegrityError as exc:
        raise SystemExit(f"Failed to seed applications: {exc}") from exc

    print("Seed complete.")
    print(f"Database: {orchestrator_db.DB_PATH}")
    print(
        "Created: "
        f"users={created_counts['users']}, "
        f"candidates={created_counts['candidates']}, "
        f"jobs={created_counts['jobs']}, "
        f"applications={created_counts['applications']}"
    )
    print("Seeded candidate IDs: cand_demo_001, cand_demo_002")
    print(f"Seeded job IDs: {seeded_jobs[0]['id']}, {seeded_jobs[1]['id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
