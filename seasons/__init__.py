"""One package per season, named y<year>. The event code decides which one is used."""
import importlib


def load(event):
    return importlib.import_module("seasons.y" + str(event)[:4])
