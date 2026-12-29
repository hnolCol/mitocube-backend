"""
Migration: create the uniqueness constraints for NotificationEmail nodes.

The notification subscription system (routers/notifications,
lib/database/neo4j/Notifications.py) stores email addresses independently of
the user database. Two uniqueness constraints protect it:

- NotificationEmail.tag    (unique, like every other entity tag)
- NotificationEmail.email  (unique, so an address cannot be subscribed twice,
  even if two admin requests race past the email_exists check)

No data migration is required for the feature itself: the NotificationEvent
nodes (default texts and recipient groups) are created on demand via MERGE.

Usage
-----
Run from the repository root with the database settings in place:

    PYTHONPATH=src python -m migration.create_notification_constraints --dry-run
    PYTHONPATH=src python -m migration.create_notification_constraints

The constraints are created with IF NOT EXISTS, so the migration is safe to
re-run. --dry-run only reports which constraints already exist.
"""
import argparse

from neo4j import Result

from lib.database.Database import get_db


CONSTRAINTS = [
    ("notification_email_tag",
     "CREATE CONSTRAINT notification_email_tag IF NOT EXISTS FOR (n:NotificationEmail) REQUIRE n.tag IS UNIQUE"),
    ("notification_email_email",
     "CREATE CONSTRAINT notification_email_email IF NOT EXISTS FOR (n:NotificationEmail) REQUIRE n.email IS UNIQUE"),
]


def get_existing_constraints(db) -> list:
    """Returns the names of the existing constraints in the database."""
    query = "SHOW CONSTRAINTS"
    r = db.connection.driver.execute_query(query, routing_="r", result_transformer_=Result.data)
    return [row["name"] for row in r]


def create_notification_constraints(db) -> list:
    """Creates the notification email constraints that do not exist yet.
    Returns the names of the constraints created."""
    existing = get_existing_constraints(db)
    created = []
    for name, query in CONSTRAINTS:
        if name in existing:
            continue
        db.connection.driver.execute_query(query, routing_="s")
        created.append(name)
    return created


def main():
    parser = argparse.ArgumentParser(description="Create the NotificationEmail tag and email uniqueness constraints.")
    parser.add_argument("--dry-run", action="store_true", help="Only report which constraints already exist.")
    args = parser.parse_args()

    db = get_db()

    existing = get_existing_constraints(db)
    missing = [name for name, _ in CONSTRAINTS if name not in existing]

    if args.dry_run:
        print(f"Existing constraints: {existing or 'none'}")
        print(f"Would create: {missing or 'none'}")
        return

    created = create_notification_constraints(db)
    print(f"Created constraints: {created or 'none'}")
    print(f"Already present: {[name for name, _ in CONSTRAINTS if name not in created] or 'none'}")


if __name__ == "__main__":
    main()
