"""Make the copy's tables, search collections, people and signing key. Run once, by tests/copy/compose.yml."""

import asyncio
import subprocess
import sys
from pathlib import Path

import asyncpg
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from api.config import settings
from scripts.init_dsql import SCHEMA_FILE, access_statements, dsql_statements
from scripts.load_showcase import init_stores

if Path("/copy/key.pem").exists():
    sys.exit()  # made on an earlier start


async def tables() -> None:
    db = await asyncpg.connect(host="tables", user="postgres", password="copy", database="postgres")
    access = [s for s in access_statements("0") if not s.startswith("AWS ")]
    for statement in [*dsql_statements(SCHEMA_FILE.read_text()), *access, "ALTER ROLE kairos PASSWORD 'copy'"]:
        await db.execute(statement.replace("CREATE INDEX ASYNC", "CREATE INDEX"))
    await db.close()


asyncio.run(tables())
for script in ("init_neo4j", "init_qdrant", "seed_regulations", "seed_users"):
    subprocess.run([sys.executable, f"scripts/{script}.py"], check=True)
init_stores(settings, "demo")
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
Path("/copy/key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
