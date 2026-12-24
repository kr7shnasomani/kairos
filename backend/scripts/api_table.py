"""Write the endpoint reference in docs/API.md from the app itself: `make api-docs`.

What a route does is the first paragraph of its docstring. Who may call it comes from the two places
the API asks: the policy action (`middleware/opa.py` with `infra/policies/kairos.rego`) and the
route's own `require_role`. What it takes is its OpenAPI schema, and what it returns is its response
model or the dicts its code returns. `tests/test_api_docs.py` fails when the document is out of date.
"""

import ast
import inspect
import re
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.dependencies import get_current_user
from api.middleware.opa import _SIGNED_WEBHOOKS, action_for
from api.services import tenant
from api.services.brief_recheck import settle_recheck
from api.services.event_bus import EventBusService
from api.services.graph import GraphService
from api.services.ot_coverage import OtCoverageService
from api.services.topology import TopologyVerificationService
from api.services.uploads import upload_link
from workers.extraction import extract_form

START, END = "<!-- endpoints: written by `make api-docs` -->", "<!-- endpoints end -->"
ROLES = ("field_worker", "engineer", "reliability", "compliance", "demo")  # admin may call everything

# Replies built somewhere other than the route: the function that builds it, or the answer in words.
BUILT_BY = {
    "POST /health/warm": "`neo4j`, and `dsql` when it is in use",
    "GET /health/connectors": "`connectors`, `active_count`, `serving_historian`",
    "GET /auth/me": "`user_id`, `email`, `role`, `site_id`",
    "GET /assets/{asset_id}/aliases": "A list of rows from `asset_alias_map`",
    "GET /assets/{asset_id}/hierarchy": GraphService.get_asset_hierarchy,
    "GET /assets/{asset_id}/ot-coverage": OtCoverageService.asset_coverage,
    "POST /documents/upload-link": upload_link,
    "POST /elicitation/upload-link": upload_link,
    "POST /documents/{document_id}/extract-form": extract_form,
    "POST /documents/{document_id}/topology/verify": TopologyVerificationService.verify_elements,
    "POST /search/synthesize/stream": "Server-sent events, see [Answers from the Copilot](#answers-from-the-copilot)",
    "GET /briefs/governor/status": EventBusService.get_governor_state,
    "GET /briefs/{brief_id}": "The brief: every column of `briefs`",
    "GET /governance/blast-radius/{document_id}": GraphService.get_blast_radius,
    "POST /elicitation/{work_order_id}/responses": "`status`, `item_id`",
    "POST /governance/quarantine/{item_id}/settle-recheck": settle_recheck,
}

# Bodies the route reads as plain JSON, so the schema has no field names.
RAW_BODY = {
    "POST /governance/conflicts/{conflict_id}/resolve": "any JSON object up to 4,000 characters; it is kept in the audit log",
    "POST /governance/quarantine/{item_id}/dispute": "`reason`",
    "POST /governance/moc/{moc_id}/approve": "`note`",
    "POST /governance/moc/webhook": "`moc_id` (required), `status` (required; approved or rejected), `approved_by`, `reason`",
}


def policy(rego: str):
    """`allowed(role, action)` as kairos.rego decides it: the grants by name, then the two catch-all rules."""
    table = rego[rego.index("roles := {"):]
    grants = {r: set(re.findall(r'"(\w+)"', re.search(rf'"{r}":\s*{{([^}}]*)}}', table)[1])) for r in ROLES}
    sensitive = set(re.findall(r'"(\w+)"', re.search(r"_sensitive_actions := {(.*?)\n}", rego, re.S)[1]))

    def allowed(role: str, action: str) -> bool:
        catch_all = role != "demo" and action not in sensitive and not (role == "compliance" and action == "write_api")
        return action in grants[role] or catch_all

    return allowed


def _calls(dependant):
    for dep in dependant.dependencies:
        yield dep.call
        yield from _calls(dep)


def who(method: str, route, allowed) -> str:
    if (method, route.path) in _SIGNED_WEBHOOKS:
        return "Signed request"
    calls = list(_calls(route.dependant))
    path = re.sub(r"{[^}]+}", "x", route.path)
    if get_current_user not in calls and action_for(method, path) is None:
        return "Open"
    gates = [c.__closure__[0].cell_contents for c in calls if getattr(c, "__qualname__", "").startswith("require_role.")]
    ok = [
        r for r in ROLES
        if all(tenant.has_role({"role": r}, *g) for g in gates)
        and ((action := action_for(method, path, r)) is None or allowed(r, action))
        and (r != "demo" or method == "GET" or (method, route.path) in tenant.DEMO_WRITE_ALLOWED)
    ]
    if not ok:
        return "Admin only"
    return "Anyone signed in" if len(ok) == len(ROLES) else ", ".join(ok).replace("_", " ").capitalize()


def fields(model: dict, schemas: dict) -> str:
    # A field with one fixed value is filled in by the API.
    return ", ".join(
        describe(name, field, name in model.get("required", []), schemas)
        for name, field in model["properties"].items() if "const" not in field
    )


def describe(name: str, schema: dict, required: bool, schemas: dict) -> str:
    """One input: its name, then whether it is needed, its choices, default and limits."""
    kinds = [schema, *schema.get("anyOf", [])]
    get = lambda key: next((k[key] for k in kinds if k.get(key) is not None), None)  # noqa: E731
    notes = ["required"] if required else []
    if choices := get("enum"):
        notes.append("one of " + ", ".join(map(str, choices)))
    elif schema.get("description"):
        notes.append(schema["description"].replace(" — ", ", "))
    if (default := get("default")) not in (None, "", [], {}):
        notes.append(f"default {default}")
    if (top := get("maximum")) is not None:
        notes.append(f"at most {top:g}")
    if ref := (get("items") or {}).get("$ref"):
        notes.append(f"a list, each with {fields(schemas[ref.rsplit('/', 1)[1]], schemas)}")
    return f"`{name}`" + (f" ({'; '.join(notes)})" if notes else "")


def takes(key: str, operation: dict, schemas: dict) -> str:
    if key in RAW_BODY:
        return RAW_BODY[key]
    out = [
        describe(p["name"], {"description": p.get("description"), **p["schema"]}, p.get("required", False), schemas)
        for p in operation.get("parameters", []) if p["in"] == "query"
    ]
    for content in operation.get("requestBody", {}).get("content", {}).values():
        body = content["schema"]
        ref = next((x["$ref"] for x in [body, *body.get("anyOf", [])] if "$ref" in x), None)
        out.append(fields(schemas[ref.rsplit("/", 1)[1]], schemas) if ref else "a JSON body")
    return ", ".join(out)


def returned_keys(function) -> list[str]:
    """The keys of every dict literal `function` returns, in order: directly, by name, or in a JSONResponse."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(function))).body[0]
    nested = {id(x) for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and n is not tree for x in ast.walk(n)}
    named, keys = {}, {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Dict):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if isinstance(target, ast.Name):
                named.setdefault(target.id, node.value)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Return) or id(node) in nested:
            continue
        value = node.value
        if isinstance(value, ast.Call) and getattr(value.func, "id", "") == "JSONResponse":
            value = next((k.value for k in value.keywords if k.arg == "content"), value)
        value = named.get(value.id) if isinstance(value, ast.Name) else value
        if isinstance(value, ast.Dict):
            for key, inner in zip(value.keys, value.values, strict=True):
                if key:
                    keys[f"`{key.value}`"] = None
                elif (spread := ast.unparse(inner).split(".")[0].split("_")[0]) == "summary":
                    keys |= dict.fromkeys(returned_keys(TopologyVerificationService.summarize))
                else:
                    keys[f"every field of the {spread}"] = None
    return list(keys)


def returns(key: str, route) -> str:
    source = BUILT_BY.get(key)
    if isinstance(source, str):
        return source
    if hasattr(route.response_model, "model_fields"):
        return ", ".join(f"`{f}`" for f in route.response_model.model_fields)
    return ", ".join(returned_keys(source or route.endpoint))


def render(app, rego: str) -> str:
    allowed, spec, sections = policy(rego), app.openapi(), {}
    for route in app.routes:
        if not getattr(route, "dependant", None) or not getattr(route, "tags", None):
            continue
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            key = f"{method} {route.path}"
            does = " ".join(route.description.split("\n\n")[0].split()) or route.summary or ""
            operation = spec["paths"].get(route.path_format, {}).get(method.lower(), {})  # empty when hidden from /docs
            lines = [f"#### `{key}`", "", does.replace(" — ", ", ").rstrip(".") + ".", "", f"- **Who:** {who(method, route, allowed)}"]
            if given := takes(key, operation, spec["components"]["schemas"]):
                lines.append(f"- **Takes:** {given}")
            if back := returns(key, route):
                code = f" ({route.status_code})" if route.status_code else ""
                lines.append(f"- **Returns{code}:** {back}")
            sections.setdefault(re.sub(r" [(]Layer [^)]*[)]", "", route.tags[0]), []).append("\n".join(lines))
    return "\n\n".join(f"### {tag}\n\n" + "\n\n".join(rows) for tag, rows in sections.items())


if __name__ == "__main__":
    from api.main import create_app

    doc = Path(sys.argv[1])
    head, rest = doc.read_text().split(START)
    table = render(create_app(), Path(sys.argv[2]).read_text())
    doc.write_text(f"{head}{START}\n\n{table}\n\n{END}{rest.split(END)[1]}")
