"""Exercise the entity dashboard contract across the actual runtime transport."""


def _execute_schema(client, session_id, execution_id, code):
    params = {"session_id": session_id, "execution_id": execution_id, "language": "sql", "code": code}
    # This fixture owns its temporary SQLite database. Use the application's
    # actual review ticket for conservative DDL classification, never disable it.
    review = client.request("execution.review", params)
    if review["confirmation_required"]:
        params["confirmation_token"] = review["confirmation_token"]
    client.request("execution.run", params)
    finished = client.event("execution.finished", execution_id=execution_id)
    assert finished["status"] == "succeeded", finished


def verify_entity_dashboard(client, session_id):
    _execute_schema(client, session_id, "entity-dashboard-ddl", """
        CREATE TABLE dashboard_entity (
            id INTEGER PRIMARY KEY,
            sample_id INTEGER REFERENCES sample(id) ON DELETE CASCADE,
            label VARCHAR(40) NOT NULL UNIQUE,
            amount NUMERIC(12,0) DEFAULT 0,
            CONSTRAINT valid_amount CHECK (amount >= 0)
        );
        CREATE INDEX dashboard_sample ON dashboard_entity(sample_id);
    """)
    request = {"session_id": session_id, "name": "dashboard_entity", "schema": "main"}
    details = client.request("explorer.details", request)
    columns = {column["name"]: column for column in details["columns"]}
    assert columns["label"]["display_type"] == "VARCHAR(40)"
    assert columns["label"]["character_maximum_length"] == 40
    assert columns["label"]["nullable"] is False
    assert columns["amount"]["numeric_precision"] == 12
    assert columns["amount"]["numeric_scale"] == 0
    assert details["primary_key"]["constrained_columns"] == ["id"]
    assert details["foreign_keys"][0]["options"]["ondelete"] == "CASCADE"
    assert details["unique_constraints"][0]["column_names"] == ["label"]
    assert details["check_constraints"][0]["name"] == "valid_amount"
    assert details["indexes"][0]["column_names"] == ["sample_id"]
    assert details["row_count"] is None and details["size_bytes"] is None
    _execute_schema(client, session_id, "entity-dashboard-alter", "ALTER TABLE dashboard_entity ADD COLUMN extra VARCHAR(80)")
    refreshed = client.request("explorer.details", {**request, "refresh": True})
    assert refreshed["columns"][-1]["character_maximum_length"] == 80
