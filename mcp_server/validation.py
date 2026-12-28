"""Validación de las entradas de tickets.

La usan el server y, antes de pedir la confirmación, quien arma el ticket: por eso no tiene imports
pesados ni efectos al importarse.
"""

import re
import unicodedata

CATEGORIES = ("IT", "HR", "Finance")

_EMAIL = re.compile(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+")
_TICKET_ID = re.compile(r"TICK-[A-Z0-9]{6}")


class InvalidInput(Exception):
    """Entrada rechazada. El mensaje se le puede mostrar a quien llama: no repite el valor recibido."""


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _has_control_chars(text: str, allowed: str = "") -> bool:
    # Cs son surrogates sueltos: SQLite no los puede guardar.
    return any(c not in allowed and unicodedata.category(c) in ("Cc", "Cs") for c in text)


def validate_email(employee_email: str) -> None:
    email = normalize_email(employee_email)
    if len(email) > 254 or _has_control_chars(email) or not _EMAIL.fullmatch(email):
        raise InvalidInput("El email no es válido.")


def validate_create(employee_email: str, category: str, description: str) -> None:
    validate_email(employee_email)
    if category not in CATEGORIES:
        raise InvalidInput(f"La categoría debe ser una de: {', '.join(CATEGORIES)}.")
    if not 10 <= len(description.strip()) <= 1000:
        raise InvalidInput("La descripción debe tener entre 10 y 1000 caracteres.")
    if _has_control_chars(description, allowed="\n\t"):
        raise InvalidInput("La descripción no puede tener caracteres de control.")


def validate_ticket_id(ticket_id: str) -> None:
    if not _TICKET_ID.fullmatch(ticket_id):
        raise InvalidInput("El ID debe tener el formato TICK- y 6 letras mayúsculas o números.")


def validate_idempotency_key(idempotency_key: str) -> None:
    if not 1 <= len(idempotency_key) <= 200 or _has_control_chars(idempotency_key):
        raise InvalidInput("La clave de idempotencia debe tener entre 1 y 200 caracteres.")
