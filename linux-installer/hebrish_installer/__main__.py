"""python -m hebrish_installer [--selftest | --screenshots DIR | --version]"""
import sys


def main() -> int:
    argv = sys.argv[1:]
    if "--version" in argv:
        from . import __version__
        print(f"hebrish-installer {__version__}")
        return 0
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    from .ui import main as ui_main
    return ui_main(argv)


if __name__ == "__main__":
    sys.exit(main())
