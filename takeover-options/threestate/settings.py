"""Trained settings shipped with the library.

    production       trained on all 502 deals of 2004-2018 (both halves); the default for new deals
    as-tested-early  trained on the 251 deals agreed before 29 June 2011: the paper's main test
    as-tested-late   trained on the 251 deals agreed from 29 June 2011: the paper's reversed test

Only aggregate parameters are stored (the timing law, the priors and the fixed constants), never data.
"""
import json
import os

from .model import Settings

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings")
DEFAULT = "production"


def available():
    return sorted(f[:-5] for f in os.listdir(HERE) if f.endswith(".json"))


def load(name=DEFAULT):
    path = name if name.endswith(".json") else os.path.join(HERE, name + ".json")
    if not os.path.exists(path):
        raise FileNotFoundError("no settings %r; available: %s" % (name, ", ".join(available())))
    with open(path) as fh:
        return Settings(json.load(fh))
