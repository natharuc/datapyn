"""Quoted relation names used by catalog introspection."""


def strip_identifier_quotes(value: str) -> str:
    text = value.strip()
    for left, right in (("[", "]"), ('"', '"'), ("`", "`")):
        if text.startswith(left) and text.endswith(right) and len(text) >= 2:
            return text[1:-1].replace(right * 2, right)
    return text


def split_qualified_name(identifier: str) -> list[str]:
    parts, current = [], []
    closing = None
    index = 0
    while index < len(identifier):
        char = identifier[index]
        if closing:
            current.append(char)
            if char == closing:
                if index + 1 < len(identifier) and identifier[index + 1] == closing:
                    current.append(closing)
                    index += 1
                else:
                    closing = None
        elif char in '["`':
            closing = "]" if char == "[" else char
            current.append(char)
        elif char == ".":
            parts.append(strip_identifier_quotes("".join(current)))
            current = []
        else:
            current.append(char)
        index += 1
    if closing:
        raise ValueError("Unclosed quoted identifier")
    parts.append(strip_identifier_quotes("".join(current)))
    return [part for part in parts if part]


def quote_identifier(db_type: str, *parts: str) -> str:
    normalized = (db_type or "").lower()
    left, right = ("[", "]") if normalized in {"sqlserver", "mssql"} else ("`", "`") if normalized in {"mysql", "mariadb", "databricks"} else ('"', '"')
    return ".".join(left + part.replace(right, right * 2) + right for part in parts if part)
