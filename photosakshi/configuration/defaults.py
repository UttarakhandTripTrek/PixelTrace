from importlib.resources import files

import yaml


def load_defaults():
    resource = files(__package__).joinpath("defaults.yaml")
    return yaml.safe_load(resource.read_text(encoding="utf-8"))
