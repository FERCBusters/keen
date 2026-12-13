"""The published API image carries the shipped configuration.

An installation runs from docker-compose.yml and a .env alone, so the image
must hold every file Keen reads from /app/config by default, and the supplied
Compose file must not hide them behind a bind mount an installation lacks.
"""

import importlib.util
import re
from pathlib import Path

import yaml
from app.core.config import settings

ROOT = Path(__file__).resolve().parents[3]
API_SERVICES = (
    "keen-api",
    "keen-worker",
    "keen-mail-worker",
    "keen-http-worker",
    "keen-imap-worker",
    "keen-beat",
)


def _yaml(name):
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))


def test_the_api_image_builds_from_the_root_and_copies_config():
    dockerfile = (ROOT / "services/api/Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^COPY config /app/config$", dockerfile, re.M)
    # Every other source path names its place under services/api, as the
    # build context is the repository root.
    sources = re.findall(r"^COPY (?!--from)(.+) \S+$", dockerfile, re.M)
    for source in sources:
        for path in source.split():
            assert path == "config" or path.startswith("services/api/"), path
    builds = _yaml("docker-compose.build.yml")["services"]
    for name in API_SERVICES:
        assert builds[name]["build"] == {
            "context": ".",
            "dockerfile": "services/api/Dockerfile",
        }, name
    steps = _yaml(".github/workflows/release.yml")["jobs"]["publish"]["steps"]
    (api,) = [
        step
        for step in steps
        if step.get("with", {}).get("file") == "services/api/Dockerfile"
    ]
    assert api["with"]["context"] == "."


def test_compose_mounts_no_configuration_from_the_host():
    services = _yaml("docker-compose.yml")["services"]
    for name in API_SERVICES:
        for volume in services[name].get("volumes", []):
            if isinstance(volume, str):
                target = volume.split(":")[1]
            else:
                target = volume.get("target", "")
            assert not target.startswith("/app/config"), (name, volume)


def test_the_shipped_files_hold_every_default_configuration_path():
    shipped = ROOT / "config"
    defaults = {
        name: field.default
        for name, field in type(settings).model_fields.items()
        if isinstance(field.default, str) and field.default.startswith("/app/config/")
    }
    assert defaults
    for name, default in defaults.items():
        assert (shipped / default.removeprefix("/app/config/")).is_file(), name
    # The release seed refuses to set up a database without these files.
    path = ROOT / "services/api/alembic/versions/0002_release_seed.py"
    spec = importlib.util.spec_from_file_location("keen_release_seed", path)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    assert set(seed.CONFIG_PATHS.values()) <= set(defaults)
