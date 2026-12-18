from django.db import connection


def lock_rows(qs):
    """
    Bloquea las filas del modelo principal.

    En Postgres hace falta OF self: un FOR UPDATE con OUTER JOIN (FK nulo)
    falla. SQLite no acepta esa cláusula y la consulta no termina.
    """
    if connection.vendor == "postgresql":
        return qs.select_for_update(of=("self",))
    return qs
