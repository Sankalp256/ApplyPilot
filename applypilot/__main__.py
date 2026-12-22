import sys

try:
    from .cli import main
except ModuleNotFoundError as e:
    sys.exit(
        f"ApplyPilot is missing a dependency ({e.name}). You're probably using the system Python instead of the project's.\n"
        "Run setup once, then use the launcher:\n"
        "  powershell -ExecutionPolicy Bypass -File .\\setup.ps1\n"
        "  .\\applypilot.cmd <command>        (or: .venv\\Scripts\\python -m applypilot <command>)"
    )

main()
