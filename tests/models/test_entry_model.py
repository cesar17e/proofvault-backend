import re
from io import StringIO
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy.dialects.postgresql import dialect
from sqlalchemy.schema import CreateColumn, CreateIndex

from app.models.entry import Entry
from app.models.entry_embedding import EntryEmbedding
from app.schemas.entry import EntryKind


def test_entry_kind_constraint_matches_public_entry_kind_enum() -> None:
    constraint = next(
        constraint
        for constraint in Entry.__table__.constraints
        if constraint.name == "ck_entries_kind"
    )
    database_kinds = set(re.findall(r"'([^']+)'", str(constraint.sqltext)))

    assert database_kinds == {kind.value for kind in EntryKind}


def test_deleting_course_unassigns_entry_without_changing_owner() -> None:
    constraint = next(
        constraint
        for constraint in Entry.__table__.foreign_key_constraints
        if constraint.name == "fk_entries_course_owner"
    )

    assert constraint.column_keys == ["course_id", "owner_id"]
    assert [element.target_fullname for element in constraint.elements] == [
        "proofvault.courses.id",
        "proofvault.courses.owner_id",
    ]
    assert constraint.ondelete == "SET NULL (course_id)"


def test_deleting_entry_cascades_to_its_embedding() -> None:
    foreign_key = next(iter(EntryEmbedding.__table__.c.entry_id.foreign_keys))

    assert foreign_key.target_fullname == "proofvault.entries.id"
    assert foreign_key.ondelete == "CASCADE"


def test_entry_full_text_migration_matches_model_and_reverses_cleanly() -> None:
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[2] / "alembic"))
    revision = scripts.get_revision("6c3bb2f6c9d4")
    assert revision.down_revision == "f4c2d8a91b7e"
    output = StringIO()
    context = MigrationContext.configure(
        dialect=dialect(), opts={"as_sql": True, "output_buffer": output}
    )

    with Operations.context(context):
        revision.module.upgrade()
        revision.module.downgrade()

    def normalize(sql: object) -> str:
        return " ".join(str(sql).split())

    column = Entry.__table__.c.search_vector
    column_ddl = normalize(CreateColumn(column).compile(dialect=dialect()))
    index = next(
        index for index in Entry.__table__.indexes
        if index.name == "ix_entries_search_vector"
    )
    index_ddl = normalize(CreateIndex(index).compile(dialect=dialect()))
    assert "TSVECTOR GENERATED ALWAYS AS" in column_ddl
    assert "STORED NOT NULL" in column_ddl
    assert re.findall(r"coalesce\((\w+), ''\)\), '([AB])'", column_ddl) == [
        ("title", "A"), ("statement", "A"), ("topic", "B")
    ]
    assert column_ddl.count("'pg_catalog.english'::regconfig") == 3
    assert "USING gin (search_vector)" in index_ddl
    assert normalize(output.getvalue()) == (
        f"ALTER TABLE proofvault.entries ADD COLUMN {column_ddl}; "
        f"{index_ddl}; DROP INDEX proofvault.ix_entries_search_vector; "
        "ALTER TABLE proofvault.entries DROP COLUMN search_vector;"
    )
