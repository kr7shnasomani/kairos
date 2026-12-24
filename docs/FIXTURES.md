# Stand-ins for plant systems

Kairos is built to sit on top of systems a plant already owns. No plant is connected, so three of them have a stand-in.

The website itself has no sample data: a page shows live data, a loading state, or an error with a retry button.

| Real system | Stand-in | How you can tell | How to connect the real one |
|---|---|---|---|
| Sensor history (historian) | 50 made-up vibration readings | `mock: true` on every `/ot/query` answer | Set `PI_WEBAPI_BASE_URL`, `PI_WEBAPI_USERNAME` and `PI_WEBAPI_PASSWORD` |
| Equipment list (EAM, such as SAP PM or Maximo) | Five assets from a file | You cannot: the sample says `SAP_PM`, as a real import would. Its ids are listed below | Write the pull from your system in `backend/connectors/cmd/connector/main.go`. Setting `EAM_ODS_ENDPOINT` only turns the file off |
| Drawing reader, when the vision model is down | One prepared drawing | `topology_source: "demo_fixture"` | Nothing to connect. Upload the drawing again when the model is back |

The bulk import on the asset register page is real and needs no plant system. OPC-UA, Honeywell Uniformance and GraphQL historians are listed by `/ot/connectors` as not built; they
never answer with an empty result, because that would look like a sensor with no readings.

---

## Sensor history

`MockHistorianClient` in `backend/connectors/internal/ot/client.go`. It returns 50 points over 30 days around 1.8 mm/s, all inside the normal range. So a repair check that uses
it always says the machine recovered.

The failure analysis page shows these readings under a "Simulated" label and does not give them to the model.

## Equipment list

`backend/connectors/fixtures/sample_assets.json`, read by `POST /eam/sync` while `EAM_ODS_ENDPOINT` is empty. `EAM_FIXTURE_PATH` names another file.

It is a list of objects with the fields `POST /assets` takes:

| Field | Type | Meaning |
|---|---|---|
| `asset_id` | string | The asset's permanent id |
| `tag_number` | string | The tag on the equipment |
| `name` | string | Its name |
| `equipment_class` | string | `pump`, `vessel`, `heat_exchanger`, `compressor` or `tank` in the sample |
| `criticality` | string | `safety_critical`, `critical` or `non_critical` |
| `site_id`, `facility_id` | string | Where it is |
| `parent_asset_id` | string or null | The equipment it belongs to |
| `eam_source` | string | The system it came from, such as `SAP_PM` |

The sample holds a pump (P-101), a vessel (V-201), a heat exchanger (HX-301), a compressor (C-401) and a tank (T-501), all on `SITE_001`.

## Drawing reader

`fixtures/pid_topology_mock.json`, mounted at `/app/fixtures`. The pipeline (`run_ocr` in `backend/workflows/document_pipeline.py`) uses it when the vision model cannot be reached
or answers with something unreadable, so a drawing never blocks the pipeline. Do not delete the file.

The page shows it as demo data. It is never used as evidence: answers, investigations, sensor coverage and permit briefs leave it out (`backend/api/services/topology.py`).

| Field | Type | Meaning |
|---|---|---|
| `drawing_id`, `title`, `revision` | string | The drawing |
| `equipment_nodes[]` | list | Equipment: `id`, `tag`, `type`, `equipment_class` |
| `isolation_valves[]` | list | Valves: `tag`, `normally_open` |
| `instrumentation_loops[]` | list | Loops: `loop_id`, `instruments[]` |
| `isolation_boundaries[]` | list | What closes off a section: `primary_isolations[]`, `requires_double_block_bleed`, `regulatory_ref` |

The sample has five pieces of equipment (P-101, TK-201, HX-301, FT-3047, PG-18), three valves, two loops and one boundary.

---

## Test recording

`fixtures/test.wav` is a short recording for trying the voice note page by hand. No code reads it.
