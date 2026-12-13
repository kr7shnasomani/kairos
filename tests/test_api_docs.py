"""The endpoint reference in docs/API.md is the one the code produces (`make api-docs`)."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOC, REGO = ROOT / "docs" / "API.md", ROOT / "infra" / "policies" / "kairos.rego"


@pytest.mark.skipif(not (DOC.exists() and REGO.exists()), reason="docs/ and infra/ are not mounted in this container")
def test_endpoint_reference_matches_the_code():
    from api.main import create_app
    from scripts.api_table import END, START, render

    written = DOC.read_text().split(START)[1].split(END)[0].strip()
    assert written == render(create_app(), REGO.read_text()), "run `make api-docs`"
    silent = [e.splitlines()[0] for e in written.split("#### ")[1:] if "**Returns" not in e]
    assert not silent, f"add these to BUILT_BY in scripts/api_table.py: {silent}"


@pytest.mark.skipif(not (DOC.exists() and (ROOT / "db" / "schema.sql").exists()), reason="docs/ and db/ are not mounted")
def test_database_page_lists_every_column():
    page = (ROOT / "docs" / "DATABASE.md").read_text()
    described = {t: set(re.findall(r"`(\w+)`", cols)) for t, cols in re.findall(r"^\*\*`(\w+)`\*\*.*\n(.*)", page, re.M)}
    sql = re.sub(r"--.*", "", (ROOT / "db" / "schema.sql").read_text())
    schema = {
        table: set(re.findall(r"^    ([a-z]\w*) +[A-Z]", body, re.M))
        for table, body in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\);", sql, re.S)
    }
    assert schema and described == schema
