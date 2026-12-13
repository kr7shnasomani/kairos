"""Infrastructure hardening from the security review (M1, M11, M14, L15).

Pure file checks. No stack, no secrets, no network. The Docker test image mounts only ./backend,
./tests and ./db, so checks on files outside those skip there and run on a full checkout.
"""

import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    # CI mounts the compose files at /repo: a single file mounted under /app leaves an empty copy in backend/.
    p = next((d / rel for d in (ROOT, Path("/repo")) if (d / rel).exists()), None)
    if p is None:
        pytest.skip(f"{rel} is not mounted in this environment")
    return p.read_text()


def _rls_tables(sql: str) -> set[str]:
    return set(re.findall(r"ALTER TABLE\s+(\w+)\s+ENABLE ROW LEVEL SECURITY", sql, re.I))


def test_every_schema_table_has_rls():
    """M1: Supabase exposes `public` tables through PostgREST, so a table without RLS is open to
    anyone holding the anon key."""
    sql = _read("db/schema.sql")
    tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+(\w+)", sql, re.I))
    assert len(tables) >= 19
    assert tables - _rls_tables(sql) == set()


def test_rls_migration_covers_the_tables_the_schema_enabled_late():
    sql = _read("db/schema.sql")
    mig = _read("db/migrations/017_enable_rls_remaining_tables.sql")
    early = {"assets", "documents", "briefs", "quarantine_items", "audit_log"}
    tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+(\w+)", sql, re.I))
    assert _rls_tables(mig) == tables - early
    assert "CREATE POLICY" not in mig  # service-role bypasses RLS; no policies on purpose


def test_caddy_caps_request_bodies_and_sets_security_headers():
    """M11/L13."""
    cf = _read("infra/caddy/Caddyfile")
    assert re.search(r"request_body\s*\{\s*max_size\s+30MB\s*\}", cf)
    assert "X-Content-Type-Options" in cf and "Referrer-Policy" in cf
    assert "encode" not in re.sub(r"#.*", "", cf)  # compression buffers the SSE answer stream


def test_store_addresses_stay_closed_without_both_secrets_and_lock_before_they_proxy():
    """Elasticsearch and Temporal have no lock of their own: Caddy is the only one in front of them."""
    compose, stores = _read("docker-compose.yml"), _read("infra/caddy/stores/stores.caddy")
    assert "CADDY_EXTRA: ${STORES_ES_AUTH:+${STORES_TEMPORAL_CERT:+stores}}" in compose
    assert "import /etc/caddy/{$CADDY_EXTRA:none}/*.caddy" in _read("infra/caddy/Caddyfile")
    es, temporal = re.sub(r"#.*", "", stores).split("temporal.{$KAIROS_DOMAIN}")
    # Outside `route`, Caddy reorders these lines and `respond` no longer sits where it is written.
    assert es.index("route {") < es.index("respond @stranger 401") < es.index("reverse_proxy @allowed") < es.index("respond 403")
    assert temporal.index("require_and_verify") < temporal.index("route {") < temporal.index("reverse_proxy @client") < temporal.index("respond 403")
    # /health/detailed calls the second one; without it a working Temporal is reported as down.
    assert "@client path /temporal.api.workflowservice.v1.WorkflowService/* /grpc.health.v1.Health/Check\n" in temporal
    allowed = [re.compile(p) for p in re.findall(r"path_regexp\('\w+', '(.+?)'\)", es)]
    assert len(allowed) == 3
    for path in ("/kairos_documents,kairos_assets_demo/_search", "/kairos_assets/_doc/P-101", "/kairos_documents/_update/D 1"):
        assert any(p.search(path) for p in allowed), path
    for path in ("/_search", "/_all/_search", "/kairos_*/_search", "/kairos_assets,x/_search", "/kairos_assets", "/kairos_new/_doc/1",
                 "/kairos_assets/_delete_by_query", "/_bulk", "/kairos_assets/_bulk"):
        assert not any(p.search(path) for p in allowed), path


def test_dev_connector_port_is_loopback_only():
    """M14: the connector forwards to the API as admin."""
    ov = _read("docker-compose.override.yml")
    assert '"127.0.0.1:8090:8090"' in ov
    assert not re.search(r'-\s*"8090:8090"', ov)


def test_connector_callers_send_the_shared_secret():
    for rel in ("backend/workers/attribution.py", "backend/api/routers/health.py"):
        assert "X-Connector-Secret" in _read(rel), rel


def test_third_party_actions_are_pinned_to_commit_shas():
    """L15: first-party `actions/*` and `github/*` may float; everything else needs a SHA."""
    wf = ROOT / ".github" / "workflows"
    if not wf.exists():
        pytest.skip(".github is not mounted in this environment")
    loose = []
    for f in sorted(wf.glob("*.yml")):
        for line in f.read_text().splitlines():
            m = re.match(r"\s*(?:-\s*)?uses:\s*([^@\s]+)@(\S+)", line)
            if not m or m[1].startswith(("actions/", "github/", "./")):
                continue
            if not re.fullmatch(r"[0-9a-f]{40}", m[2]):
                loose.append(f"{f.name}: {m[1]}@{m[2]}")
    assert loose == []


def test_every_test_file_is_in_the_unit_list_or_named_here_as_needing_the_stack():
    """`make test-unit` and CI run tests/unit.txt. Eleven suites were once left out and never ran on a push."""
    needs_stack = {
        "annotations", "assets", "audit_log", "auth", "briefs", "compliance", "contract", "db_writes", "documents",
        "elicitation", "events", "governance", "health", "ot_connector", "search",
    }
    here = Path(__file__).parent
    unit = set((here / "unit.txt").read_text().split())
    assert unit == {f"tests/{f.name}" for f in here.glob("test_*.py")} - {f"tests/test_{n}.py" for n in needs_stack}


def test_no_supabase_policy_lets_a_login_round_the_api():
    """Every login holds a Supabase token, so any policy for `authenticated` bypasses roles and caps.
    The vault's two let the public demo login read every file and upload without limit."""
    sql = re.sub(r"--.*", "", _read("db/schema.sql"))
    assert "CREATE POLICY" not in sql
    mig = _read("db/migrations/019_close_direct_supabase_access.sql")
    for name in ("authenticated_read", "authenticated_insert", "briefs_recipient_isolation", "quarantine_submitter_isolation"):
        drop = f"DROP POLICY IF EXISTS {name} ON"
        assert drop in sql and drop in mig, name


def test_compose_hardening():
    dc = _read("docker-compose.yml")
    assert 'security_opt: ["no-new-privileges:true"]' in dc
    assert "--maxmemory-policy volatile-lru" in dc  # allkeys-lru may evict queued Celery work
    go = dc.split("\n  kairos-backend-go:\n")[1].split("\n  # ====")[0]
    assert not re.search(r"^\s+env_file:", go, re.M)  # it needs none of the cloud keys
    # A tag that moves is never re-pulled by `make prod`; a pin changes through a reviewed PR.
    assert [i for i in re.findall(r"^\s+image: (\S+)", dc, re.M) if i.endswith("-alpine")] == []


def test_the_server_runs_without_the_api_once_it_lives_on_lambda():
    """`make prod PROD_API=` leaves these out; a `depends_on` on one of them would start it again."""
    services = yaml.safe_load(_read("docker-compose.yml"))["services"]
    elsewhere = {"kairos-opa", "kairos-backend-api", "kairos-backend-go", "kairos-redis"}
    for name in ("elasticsearch", "temporal-postgres", "temporal", "celery-worker", "temporal-activity-worker", "elicitation-worker", "caddy"):
        assert not elsewhere & set(services[f"kairos-{name}"].get("depends_on", [])), name
    assert services["kairos-celery-worker"]["environment"]["GO_CONNECTOR_URL"].startswith("${GO_CONNECTOR_URL:-")


def test_a_blank_setting_has_no_comment_on_its_line():
    """Compose reads `NAME=   # note` as the value "# note", which once pointed Redis at a comment."""
    assert re.findall(r"^([A-Z0-9_]+)=[ \t]+#", _read(".env.example"), re.M) == []


def test_caddy_does_not_advertise_the_unpublished_http3_port():
    assert re.search(r"protocols h1 h2\s*\n", _read("infra/caddy/Caddyfile"))
    assert "443:443/udp" not in _read("docker-compose.yml")


def test_the_celery_worker_accepts_the_installed_redis_client():
    """celery 5.7 beside redis 5.0.6 passed every test here, and the worker exited at startup."""
    from types import SimpleNamespace

    from kombu.transport.redis import Channel

    assert Channel._get_client(SimpleNamespace(global_keyprefix=""))


def test_the_lambda_package_runs_the_same_opa_and_python_as_the_server():
    """The server and the Lambda copy must decide the same way. The package also ships compiled files
    only, and those load on no other Python version."""
    dockerfile, compose = _read("infra/lambda/Dockerfile"), _read("docker-compose.yml")
    assert re.search(r"openpolicyagent/opa:([\d.]+)", dockerfile)[1] == re.search(r"openpolicyagent/opa:([\d.]+)", compose)[1]
    assert set(re.findall(r"lambda/python:([\d.]+)", dockerfile)) == {f"{sys.version_info.major}.{sys.version_info.minor}"}
    assert not re.search(r"^FROM (?!scratch)(?!.*@sha256:)", dockerfile, re.M)


def test_the_lambda_function_fails_closed_and_wakes_by_its_own_route():
    def env(name: str) -> dict[str, str]:
        lines = _read(f"infra/lambda/{name}.env").splitlines()
        return dict(line.split("=", 1) for line in lines if line and line[0] != "#")

    assert env("api")["APP_ENV"] == env("connector")["APP_ENV"] == "production"
    assert env("api")["AWS_LWA_PASS_THROUGH_PATH"] == "/health/warm"


def test_the_lambda_api_sends_the_security_headers_caddy_sends():
    caddy = re.findall(r'^\t\t([A-Z][\w-]+) "([^"]+)"$', _read("infra/caddy/Caddyfile"), re.M)
    assert len(caddy) == 4
    assert sorted(caddy) == sorted(re.findall(r'--header "([\w-]+):([^"]+)"', _read("infra/lambda/run.sh")))
    assert "--no-server-header" in _read("infra/lambda/run.sh")


def test_the_lambda_settings_leave_out_defaults_and_give_the_connector_only_its_own():
    _read("infra/lambda/settings.py")  # skips where infra/ is not mounted
    spec = importlib.util.spec_from_file_location("lambda_settings", ROOT / "infra/lambda/settings.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    server = {
        "QDRANT_URL": "https://q.example", "ELASTICSEARCH_INDEX_ASSETS": "kairos_assets", "NOT_A_SETTING": "x",
        "REDIS_URL": "redis://localhost:6379", "REDIS_CLOUD_URL": "redis://cloud", "CELERY_BROKER_URL": "redis://kairos-redis:6379/1",
        "OTEL_EXPORTER_OTLP_HEADERS": "h", "APP_ENV": "development", "INTERNAL_API_KEY": "k", "CONNECTOR_SHARED_SECRET": "s", "PI_WEBAPI_BASE_URL": "",
        "FASTAPI_URL": "https://api.example", "GO_CONNECTOR_URL": "https://go.example",
    }
    own = {"APP_ENV": "production"}
    assert module.settings_for("api", server, own) == {
        "QDRANT_URL": "https://q.example", "INTERNAL_API_KEY": "k", "CONNECTOR_SHARED_SECRET": "s",
        "OTEL_EXPORTER_OTLP_HEADERS": "h", "APP_ENV": "production",
        "REDIS_URL": "redis://cloud", "GO_CONNECTOR_URL": "https://go.example",
    }
    assert module.settings_for("connector", server, own) == {
        "FASTAPI_URL": "https://api.example", "INTERNAL_API_KEY": "k", "CONNECTOR_SHARED_SECRET": "s", "APP_ENV": "production",
    }
