"""``python -m bjlab`` runs the CLI, same as the ``bjlab`` command."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
