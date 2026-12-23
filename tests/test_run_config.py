"""Run configs: a setting that nothing reads is an error, not a run with the defaults."""

from pathlib import Path

import pytest
import yaml

from ldbench import load, profiles, request, runconfig

ROOT = Path(__file__).parent.parent


def config(**more):
    return {"targets": [{"name": "a", "source": "484"}], **more}


@pytest.mark.parametrize(("d", "message"), [
    (config(repetition=5), "unknown setting 'repetition' in the run config; did you mean 'repetitions'?"),
    (config(variants=[{"name": "v", "sesion": {"a": "b"}}]), "'sesion' in variant v; did you mean 'session'?"),
    ({"targets": [{"name": "a", "source": "484", "catalogs": {}}]}, "'catalogs' in target a; did you mean 'catalog'?"),
    (config(zzz=1), "'zzz' in the run config; known: access_control, "),
])
def test_an_unknown_setting_is_refused(d, message):
    with pytest.raises(ValueError, match="unknown setting") as e:
        runconfig.from_dict(d)
    assert message in str(e.value)


def test_an_unknown_load_setting_is_refused():
    with pytest.raises(ValueError, match="'user' in the load section; did you mean 'users'"):
        load.LoadSpec.from_dict({"user": [1]})


@pytest.mark.parametrize("file", sorted(ROOT.glob("configs/*.yaml")), ids=lambda f: f.name)
def test_the_example_configs_are_valid(file):
    runconfig.check_keys(yaml.safe_load(file.read_text()), runconfig.RUN_KEYS, file.name)
    runconfig.load(file)


@pytest.mark.parametrize("load_preset", [None, *profiles.load_presets()])
@pytest.mark.parametrize("variants", [None, *profiles.variants()])
def test_every_setting_of_a_request_is_known(load_preset, variants):
    req = request.Request(targets=["483", "484"], load_preset=load_preset, variants=variants, description="d")
    d = request.to_run_config(req)
    runconfig.from_dict(d)
    if load_preset:
        load.LoadSpec.from_dict(d["load"])
