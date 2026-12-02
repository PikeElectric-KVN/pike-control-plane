def escape_like(value: str) -> str:
    """Escape LIKE/ILIKE wildcards so user input matches literally.

    Use with an explicit escape character: ``column.ilike(f"%{escape_like(q)}%", escape="\\\\")``.
    """
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
