"""Punto de entrada de Nubbix Desk. El uso está en `desk.cli`."""

import sys

if __name__ == "__main__":
    try:
        from desk.cli import main  # acá adentro: los imports tardan y se los puede cortar con Ctrl+C

        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
