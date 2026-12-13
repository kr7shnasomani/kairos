#!/bin/bash
# Start OPA and the API side by side. The API opens its port only once OPA answers (api/main.py).
# If either stops, so does the script, and Lambda replaces the copy: without OPA the API would go on
# refusing every request.
export PYTHONPATH=/opt/python:/var/task OPA_URL=http://127.0.0.1:8181
# Nothing in the API reads a task's result, and the result store would hold a Redis connection per copy.
export CELERY_BROKER_URL="$REDIS_URL" CELERY_RESULT_BACKEND=disabled://
# The headers Caddy adds on the server (infra/caddy/Caddyfile). Nothing stands in front of the API here.
HEADERS=(--no-server-header --header "X-Content-Type-Options:nosniff" --header "Referrer-Policy:no-referrer"
  --header "X-Frame-Options:DENY" --header "Strict-Transport-Security:max-age=31536000")

/opt/bin/opa run --server --addr 127.0.0.1:8181 --log-level error /var/task/policies &
python3 -m uvicorn api.main:app --host 127.0.0.1 --port "$AWS_LWA_PORT" --forwarded-allow-ips '*' "${HEADERS[@]}" &

wait -n
# shellcheck disable=SC2046  # one process id per word is the point
kill $(jobs -p) 2>/dev/null  # or the restart finds the port taken
exit 1
