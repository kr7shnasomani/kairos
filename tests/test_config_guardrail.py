"""Prod fail-closed guardrail — Settings refuses insecure defaults when APP_ENV=production.

Pure logic, no network. `_env_file=None` skips the .env layer; explicit kwargs win over OS env.
"""

import pytest

from api.config import Settings

# All guarded secrets set to non-default values → a valid prod config.
SAFE = dict(
    _env_file=None,
    APP_DEBUG=False,
    APP_SECRET_KEY="prod-secret",
    INTERNAL_API_KEY="prod-internal-key",
    NEO4J_PASSWORD="prod-neo4j-pw",
    DSQL_ENDPOINT="d", S3_VAULT_HOST="b", COGNITO_USER_POOL_ID="p", COGNITO_CLIENT_ID="c",
    MOC_WEBHOOK_SECRET="hook",
)


def test_prod_boots_when_all_secrets_set():
    Settings(APP_ENV="production", **SAFE)  # must not raise


def test_prod_refuses_default_internal_api_key():
    bad = {**SAFE, "INTERNAL_API_KEY": "kairos-internal-dev-key"}
    with pytest.raises(ValueError, match="INTERNAL_API_KEY"):
        Settings(APP_ENV="production", **bad)


@pytest.mark.parametrize("name", ["DSQL_ENDPOINT", "S3_VAULT_HOST", "COGNITO_USER_POOL_ID", "COGNITO_CLIENT_ID"])
def test_prod_refuses_to_start_without_a_store(name):
    with pytest.raises(ValueError, match=name):
        Settings(APP_ENV="production", **{**SAFE, name: ""})


def test_prod_refuses_app_debug_true():
    bad = {**SAFE, "APP_DEBUG": True}
    with pytest.raises(ValueError, match="APP_DEBUG"):
        Settings(APP_ENV="production", **bad)


def test_dev_ignores_defaults():
    Settings(APP_ENV="development", _env_file=None,
             INTERNAL_API_KEY="kairos-internal-dev-key", APP_DEBUG=True)  # must not raise


def test_temporal_connects_plainly_without_a_certificate_and_refuses_half_of_one():
    from types import SimpleNamespace

    from api.dependencies import _temporal_tls

    def tls(cert: str, key: str):
        return _temporal_tls(SimpleNamespace(TEMPORAL_TLS_CERT=cert, TEMPORAL_TLS_KEY=key))

    assert tls("", "") is None
    both = tls("Y2VydA==", "a2V5")  # the PEM bodies in, PEM files out
    assert both.client_cert == b"-----BEGIN CERTIFICATE-----\nY2VydA==\n-----END CERTIFICATE-----\n"
    assert both.client_private_key == b"-----BEGIN PRIVATE KEY-----\na2V5\n-----END PRIVATE KEY-----\n"
    for half in (("Y2VydA==", ""), ("", "a2V5")):
        with pytest.raises(ValueError, match="set together"):
            tls(*half)
