"""The passwords, keys and cloud server address, from private.ini.

The code is public, so none of them can be in it. private.example.ini explains each one.
"""
import configparser
import os
import secrets
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "private.ini")
EXAMPLE = os.path.join(HERE, "private.example.ini")


def read(path):
    """Returns (settings, what's wrong with them or an empty string)"""
    parser = configparser.ConfigParser(interpolation=None)  # a password can have a % in it
    try:
        with open(path, encoding="utf-8-sig") as file:  # Notepad can add a marker to the start
            parser.read_file(file)
        found = dict(parser["piscout"])
    except FileNotFoundError:
        return {}, "There is no private.ini, which holds the passwords."
    except (configparser.Error, KeyError, UnicodeDecodeError):
        return {}, "private.ini can't be read. Compare it with private.example.ini."
    blank = [name for name in ("AUTH", "ADMIN") if not found.get(name.lower(), "").strip()]
    return found, "private.ini needs a password for %s." % " and ".join(blank) if blank else ""


_found, problem = read(FILE)

# A blank password would let everyone in, so a missing one is replaced with something nobody could guess
AUTH = _found.get("auth", "").strip() or secrets.token_hex()
ADMIN = _found.get("admin", "").strip() or secrets.token_hex()
SERVER = _found.get("server", "").strip().rstrip("/")
TBA_KEY = _found.get("tba_key", "").strip()


def check():
    """Stops the program with an explanation if the passwords haven't been set"""
    if not problem:
        if not TBA_KEY:
            print("There is no TBA_KEY in private.ini, so nothing can come from The Blue Alliance.")
        return
    print("\nPiScout can't start. " + problem)
    if not os.path.exists(FILE):
        shutil.copyfile(EXAMPLE, FILE)
        print("One has been made for you.")
    print("Fill in %s and start again.\n" % FILE)
    try:
        input("Press Enter to exit")  # so the window stays open
    except (EOFError, RuntimeError):
        pass  # there's no window
    sys.exit(1)
