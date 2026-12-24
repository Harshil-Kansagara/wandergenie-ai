import psycopg


def is_database_up(database_url: str) -> bool:
    """Tell whether PostgreSQL answers a simple query."""
    try:
        with psycopg.connect(database_url, connect_timeout=2) as connection:
            connection.execute("SELECT 1")
    except psycopg.Error:
        return False
    return True
