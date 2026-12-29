import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()      # before anything else: the render process of a frozen app starts here
    from openrevu.quick.app import main
    sys.exit(main())
