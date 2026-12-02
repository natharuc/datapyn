"""Complete SQLite constraints from PRAGMAs when DDL regex reflection is partial."""


def complete_sqlite_constraints(connection, name, schema, details):
    # SQLAlchemy's inline UNIQUE parser misses types with a size, e.g.
    # VARCHAR(40). The index origin distinguishes UNIQUE from primary keys.
    unique = details.get("unique_constraints", [])
    for index_name, origin in connection.execute("SELECT name, origin FROM pragma_index_list(?, ?)", (name, schema)):
        if origin != "u":
            continue
        columns = [row[0] for row in connection.execute("SELECT name FROM pragma_index_info(?, ?) ORDER BY seqno", (index_name, schema))]
        if not any(item.get("column_names") == columns for item in unique):
            unique.append({"name": None, "column_names": columns})
    details.update({"unique_constraints": unique, "unique_constraints_supported": True})

    # Preserve constraint names from reflection and read the actual actions,
    # including those declared inline, from SQLite's authoritative catalog.
    reflected = details.get("foreign_keys", [])
    groups = {}
    query = 'SELECT id, seq, "table", "from", "to", on_update, on_delete FROM pragma_foreign_key_list(?, ?) ORDER BY id, seq'
    for key_id, _seq, table, source, target, on_update, on_delete in connection.execute(query, (name, schema)):
        key = groups.setdefault(key_id, {"name": None, "constrained_columns": [], "referred_schema": schema,
                                         "referred_table": table, "referred_columns": [],
                                         "options": {"onupdate": on_update, "ondelete": on_delete}})
        key["constrained_columns"].append(source)
        key["referred_columns"].append(target)
    for key in groups.values():
        match = next((item for item in reflected if item.get("constrained_columns") == key["constrained_columns"]
                      and item.get("referred_table") == key["referred_table"]), None)
        if match:
            key["name"] = match.get("name")
            key["options"] = {**match.get("options", {}), **key["options"]}
            if all(column is None for column in key["referred_columns"]):
                key["referred_columns"] = match.get("referred_columns", key["referred_columns"])
    details.update({"foreign_keys": list(groups.values()), "foreign_keys_supported": True})
