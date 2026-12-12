"""Validate the Marketplace layout and build a reproducible manual installation ZIP."""

import json
import re
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "octopus_spain"


def build_release() -> Path:
    """Package only runtime assets, preserving Home Assistant's directory layout."""

    manifests = list((ROOT / "custom_components").glob("*/manifest.json"))
    if manifests != [COMPONENT / "manifest.json"]:
        raise ValueError("Expected one integration under custom_components")
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    repository = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    if manifest["domain"] != COMPONENT.name or manifest["name"] != repository["name"]:
        raise ValueError("Marketplace name or domain mismatch")
    version = manifest["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Expected a stable version")
    for doc, marker in (
        ("CHANGELOG.md", f"## {version} "),
        ("README.md", f"octopus-invoice-card.js?v={version}"),
    ):
        if marker not in (ROOT / doc).read_text(encoding="utf-8"):
            raise ValueError(f"{doc} is missing the current version")
    for required in (
        "__init__.py",
        "config_flow.py",
        "services.yaml",
        "translations/es.json",
        "translations/en.json",
        "www/octopus-invoice-card.js",
    ):
        if not (COMPONENT / required).is_file():
            raise ValueError(f"Missing file: {required}")

    files = {}
    for pattern in (
        "*.py",
        "manifest.json",
        "strings.json",
        "services.yaml",
        "translations/*.json",
        "www/*.js",
        "brand/*.png",
    ):
        for path in COMPONENT.glob(pattern):
            if path.is_symlink() or not path.resolve().is_relative_to(COMPONENT):
                raise ValueError("Unexpected link in the package")
            data = path.read_bytes()
            if path.suffix != ".png":
                data = data.replace(b"\r\n", b"\n")
            files[path.relative_to(ROOT).as_posix()] = data

    output = ROOT / "dist" / f"octopus_spain-{version}.zip"
    output.parent.mkdir(exist_ok=True)
    with ZipFile(output, "w") as archive:
        for name, data in sorted(files.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
    with ZipFile(output) as archive:
        if archive.testzip() or {name: archive.read(name) for name in archive.namelist()} != files:
            raise ValueError("Archive verification failed")
    print(output.name, len(files), "files, sha256", sha256(output.read_bytes()).hexdigest())
    return output


if __name__ == "__main__":
    build_release()
