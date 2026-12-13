"""A function's settings as the JSON the AWS CLI takes: `settings.py api|connector < .env`.

Run by tools/lambda_deploy.sh in the backend image. Lambda allows 4 KB of settings in all, so the API's
leave out every one that only repeats a default in api/config.py. Prints values: never run it on a
terminal. The names alone go to stderr.
"""

import json
import sys
from io import StringIO
from pathlib import Path

from dotenv import dotenv_values

# The connector gets these and nothing else, as in docker-compose.yml.
CONNECTOR = (
    "FASTAPI_URL", "INTERNAL_API_KEY", "CONNECTOR_SHARED_SECRET", "PI_WEBAPI_BASE_URL", "PI_WEBAPI_USERNAME",
    "PI_WEBAPI_PASSWORD", "OPCUA_ENDPOINT_URL", "UNIFORMANCE_BASE_URL", "HISTORIAN_GRAPHQL_URL", "EAM_ODS_ENDPOINT",
)
# The API reads these straight from the environment, not through Settings.
DIRECT = ("CONNECTOR_SHARED_SECRET", "GO_CONNECTOR_URL", "OTEL_EXPORTER_OTLP_HEADERS")


def settings_for(function: str, env: dict[str, str], own: dict[str, str]) -> dict[str, str]:
    if function == "connector":
        return {name: env[name] for name in CONNECTOR if env.get(name)} | own
    from api.config import Settings

    # One Redis address, not three copies: run.sh gives Celery the same one, and the space is needed.
    env = {name: value for name, value in env.items() if name not in ("CELERY_BROKER_URL", "CELERY_RESULT_BACKEND")}
    if cloud := env.get("REDIS_CLOUD_URL"):
        env["REDIS_URL"] = cloud
    defaults = {name: field.default for name, field in Settings.model_fields.items()}
    chosen = {
        name: value for name, value in env.items()
        if name in defaults and value.lower() != str(defaults[name] if defaults[name] is not None else "").lower()
    }
    return chosen | {name: env[name] for name in DIRECT if env.get(name)} | own


if __name__ == "__main__":
    function = sys.argv[1]
    own = dotenv_values(Path(__file__).with_name(f"{function}.env"), interpolate=False)
    variables = settings_for(function, dotenv_values(stream=StringIO(sys.stdin.read()), interpolate=False), own)
    size = len(json.dumps(variables, separators=(",", ":"), ensure_ascii=False).encode())  # as AWS measures it
    sys.stderr.write(f"{function}: {len(variables)} settings, {size} of 4096 bytes: {' '.join(sorted(variables))}\n")
    if size > 4096:
        sys.exit(f"{function}: the settings do not fit Lambda's 4 KB")
    json.dump({"Variables": variables}, sys.stdout)
