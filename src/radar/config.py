import yaml

from radar.db import ROOT


def load_config(path=ROOT / "configs" / "default.yaml"):
    with open(path, encoding="utf-8") as handle:
        return yaml.safe_load(handle)
