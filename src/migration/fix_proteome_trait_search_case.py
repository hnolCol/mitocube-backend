"""
Migration: lowercase the search property of proteome traits.

The proteome traits (Proteome:Trait nodes, e.g. the Homo sapiens reference
proteome) store their search string in the `s` property, which is built
from the proteome tag, description and name. Unlike all other traits,
this value was written with the original casing. The trait search
(/api/attributes/traits/q) lowercases the search tokens and matches with
the case-sensitive CONTAINS, so searching e.g. "homo" never found the
"Homo sapiens" proteome trait.

The write path (add_proteome_details) now lowercases `s`; this migration
lowercases the already stored proteome trait search properties.

Usage
-----
Run from the repository root with the database settings in place:

    PYTHONPATH=src python -m migration.fix_proteome_trait_search_case --dry-run
    PYTHONPATH=src python -m migration.fix_proteome_trait_search_case

Use --dry-run first to see how many proteome traits would be updated.
"""
import argparse

from neo4j import Result

from lib.database.Database import get_db


def get_outdated_proteome_traits(db) -> list:
    """Returns the proteome traits whose search property is not lowercase yet."""
    query = (
        "MATCH (p:Proteome:Trait) "
        "WHERE p.s IS NOT NULL AND p.s <> toLower(p.s) "
        "RETURN p.tag AS tag, p.s AS s "
        "ORDER BY p.tag"
    )
    return db.connection.driver.execute_query(query, routing_="r", result_transformer_=Result.data)


def lowercase_proteome_trait_search(db) -> int:
    """Lowercases the search property of all proteome traits and returns the number of updated nodes."""
    query = (
        "MATCH (p:Proteome:Trait) "
        "WHERE p.s IS NOT NULL AND p.s <> toLower(p.s) "
        "SET p.s = toLower(p.s) "
        "RETURN count(p) "
    )
    r = db.connection.driver.execute_query(query, routing_="w", result_transformer_=Result.value)
    return r[0]


def run(dry_run: bool = False) -> None:
    db = get_db()
    outdated = get_outdated_proteome_traits(db)
    for proteome in outdated:
        print(f"{'Would update' if dry_run else 'Updating'} proteome trait "
              f"{proteome['tag']}: '{proteome['s']}' -> '{proteome['s'].lower()}'")
    if dry_run:
        print(f"{len(outdated)} proteome trait(s) would be updated.")
        return
    updated = lowercase_proteome_trait_search(db)
    print(f"{updated} proteome trait(s) updated.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Lowercase the search property of proteome traits.")
    parser.add_argument("--dry-run", action="store_true", help="Only print what would be updated.")
    args = parser.parse_args()
    run(dry_run=args.dry_run)
