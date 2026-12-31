"""Validación de lo que escribe el empleado, antes de gastar una llamada al LLM."""

import unicodedata

from desk.mcp_client import clean_text
from mcp_server.validation import InvalidInput, validate_email

_YES = {"s", "si", "sí"}


def validate_input(query: str, user_email: str, max_query_chars: int) -> str:
    """Devuelve la consulta lista para mandar, o lanza InvalidInput."""
    validate_email(user_email)
    if not query.strip():
        raise InvalidInput("La consulta está vacía.")
    if len(query) > max_query_chars:
        raise InvalidInput(f"La consulta no puede superar los {max_query_chars} caracteres.")
    # Los bytes inválidos de la terminal llegan como surrogates sueltos, que no se pueden serializar.
    return clean_text(query)


def is_yes(typed: str) -> bool:
    """Si lo que contestó el empleado aprueba el ticket. Cualquier otra cosa es un no."""
    # NFC: algunas terminales mandan la tilde como un carácter aparte.
    return unicodedata.normalize("NFC", typed).strip().lower() in _YES
