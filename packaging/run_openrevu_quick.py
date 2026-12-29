"""Entry point for the packaged Qt Quick interface (PyInstaller)."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()      # before PySide6 or openrevu: the render process of a frozen app starts here
    if sys.argv[1:2] == ["--selftest"]:
        from openrevu.quick.selftest import selftest
        raise SystemExit(selftest(sys.argv[2] if len(sys.argv) > 2 else None))
    from openrevu.quick.app import main
    raise SystemExit(main())
