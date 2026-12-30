"""Copies scouting data from the local server to the one in serverinfo.SERVER.

piscout.py does this by itself whenever something has changed and there's internet. Run this
file to send the current event again, for example if the remote server was replaced.
"""
import hashlib
import json
import os

import requests

import serverinfo
from event import CURRENT_EVENT

LOCAL = "http://127.0.0.1:8000"
SENT = os.path.join("cache", "uploaded.json")  # what the remote server already has


def _sent():
    try:
        with open(SENT) as file:
            return json.load(file)
    except (OSError, ValueError):
        return {}


def _fingerprint(bundle):
    # Ids change every time a file is loaded, even when the data doesn't
    records = [{k: v for k, v in record.items() if k != "Id"} for record in bundle["records"]]
    return hashlib.sha256(json.dumps({**bundle, "records": records}, sort_keys=True).encode()).hexdigest()


def _send(bundle):
    """Returns a problem, or None if the remote server has it"""
    reply = requests.post(
        serverinfo.SERVER + "/sync", data={"auth": serverinfo.AUTH}, files={"file": ("event.json", json.dumps(bundle))}, timeout=(5, 120)
    )
    if reply.status_code == 401:
        return "the remote server has a different AUTH password"
    if reply.status_code == 404:
        return "the remote server is running an older version of PiScout and needs to be updated"
    if reply.status_code == 400:
        return reply.text
    reply.raise_for_status()
    # Wi-Fi that needs a login answers everything with its own page
    if reply.text != "%d records uploaded" % len(bundle["records"]):
        return "something other than PiScout answered. Does the Wi-Fi need a login?"
    return None


def upload(everything=False):
    """Sends each event that changed since it was last sent. Returns a list of messages"""
    if not serverinfo.SERVER:
        return []
    reply = requests.post(LOCAL + "/export", data={"auth": serverinfo.AUTH}, timeout=30)
    reply.raise_for_status()
    sent, messages = _sent(), []
    for bundle in reply.json():
        event = bundle["event"]
        name, fingerprint = "%s %s" % (serverinfo.SERVER, event), _fingerprint(bundle)
        if sent.get(name) == fingerprint and not (everything and event == CURRENT_EVENT):
            continue
        try:
            problem = _send(bundle)
        except (requests.ConnectionError, requests.Timeout):
            return messages + ["Not uploaded: no connection to %s. It will be sent when there is one." % serverinfo.SERVER]
        except requests.RequestException as e:
            problem = str(e)
        if problem:
            messages.append("%s NOT UPLOADED: %s" % (event, problem))
            continue
        sent[name] = fingerprint
        os.makedirs(os.path.dirname(SENT), exist_ok=True)
        with open(SENT, "w") as file:
            json.dump(sent, file)
        messages.append("%s: %d records uploaded to %s" % (event, len(bundle["records"]), serverinfo.SERVER))
    return messages


_copied = None


def copyPicklists():
    """Brings the current event's picklists back from the remote server, where they're edited. Returns a list of messages"""
    global _copied
    if not serverinfo.SERVER:
        return []
    try:
        reply = requests.post(serverinfo.SERVER + "/picklistExport", data={"auth": serverinfo.AUTH, "event": CURRENT_EVENT}, timeout=(5, 30))
        if reply.status_code != 200 or reply.text == _copied:
            return []
        count = sum(not item["Deleted"] for item in reply.json())
    except (requests.RequestException, ValueError, TypeError, KeyError):
        return []  # no connection, or something else answered. upload() says so when it matters
    local = requests.post(LOCAL + "/picklistImport", data={"auth": serverinfo.AUTH}, files={"file": ("picklists.json", reply.content)}, timeout=30)
    local.raise_for_status()
    _copied = reply.text
    return ["%s: %d picklist%s copied from %s" % (CURRENT_EVENT, count, "" if count == 1 else "s", serverinfo.SERVER)] if reply.json() else []


if __name__ == "__main__":
    serverinfo.check()
    try:
        print("\n".join(upload(everything=True)) or "There is nothing to upload.")
    except requests.RequestException as e:
        print("Upload failed, nothing was lost. Is PiScout running?")
        print(e)
    input("Press Enter to exit")
