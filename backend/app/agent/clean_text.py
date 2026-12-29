def clean_text(text: str) -> str:
    """Keep text from outside on one line and in one column, so it cannot look like ours."""
    return " ".join(text.replace("|", " ").split())
