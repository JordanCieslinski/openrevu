"""Entry point for the packaged OpenRevuMCP program (PyInstaller): the stdio server that Claude starts."""
from openrevu.mcp_server import main

if __name__ == "__main__":
    raise SystemExit(main())
