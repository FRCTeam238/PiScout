"""Watches the Sheets folder, sends each new CSV file to the local server, and uploads changes when there's internet.

The file name doesn't matter. The server works out what is in the file from its header row.
"""
import os
import threading
import time

import requests

import serverinfo
import upload

FOLDER = "Sheets"
UPLOAD_EVERY = 60  # seconds between checks for changes made on the website, or for a connection


def csvFiles():
    """The CSV files in the folder, and when each was changed: {name: (time, size)}"""
    found = {}
    for entry in os.scandir(FOLDER):
        # OpenOffice makes a ".~lock" file next to any file it has open. That isn't scouting data
        if entry.name.lower().endswith(".csv") and not entry.name.startswith((".", "~")):
            try:
                info = os.stat(entry.path)
                found[entry.name] = (info.st_mtime_ns, info.st_size)
            except OSError:
                pass  # it was just removed
    return found


def read(name):
    """Reads a file once it has finished copying, which can take a while from a flash drive"""
    path = os.path.join(FOLDER, name)
    before = None
    for _ in range(60):
        try:
            with open(path, "rb") as file:
                data = file.read()
            if data == before:
                return data
            before = data
        except PermissionError:
            pass  # Windows is still writing it
        time.sleep(0.5)
    raise OSError("another program is still using the file")


def load(name):
    reply = requests.post(
        upload.LOCAL + "/importCSV", data={"auth": serverinfo.AUTH}, files={"file": (name, read(name))}, timeout=120
    )
    reply.raise_for_status()
    return reply.text


def uploadChanges(wake):
    """Runs alongside the watcher so a slow connection never holds up an import"""
    last = None
    while True:
        try:
            messages = upload.upload() + upload.copyPicklists()
        except requests.RequestException:
            messages = None  # the local server isn't ready
        except Exception as e:
            messages = ["Upload problem: %s: %s" % (type(e).__name__, e)]
        if messages and messages != last:
            print("\n" + "\n".join(messages))
        last = messages
        if wake.wait(5 if messages is None else UPLOAD_EVERY):
            wake.clear()
            last = None  # say what happened after every import, even if it's the same as before


def main():
    serverinfo.check()
    os.makedirs(FOLDER, exist_ok=True)
    done = csvFiles()
    print("PiScout is watching the %s folder" % FOLDER)
    if done:
        print("Files that were already there are not loaded again. To load one, remove it and copy it back in.")
    wake = threading.Event()
    threading.Thread(target=uploadChanges, args=(wake,), daemon=True).start()
    while True:
        time.sleep(0.25)
        files = csvFiles()
        done = {name: done[name] for name in files if name in done}  # one that is removed and added again is loaded again
        for name in sorted((n for n in files if files[n] != done.get(n)), key=files.get):  # oldest first
            print("\nLoading " + name)
            try:
                print(load(name))
            except Exception as e:
                print("NOT IMPORTED, nothing was changed. %s: %s" % (type(e).__name__, e))
                print("Fix the problem, then remove the file and copy it in again.")
            done[name] = csvFiles().get(name)
            wake.set()


if __name__ == "__main__":
    main()
