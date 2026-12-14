"""Build the patch-only Windows ZIP from a supported local copy of th165.exe."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile

import teleport_mod


ROOT = Path(__file__).resolve().parent
PACKAGE_FILES = ("Apply-Mod.cmd", "Apply-Mod.ps1", "README.txt")
ZIP_NAME = "th165_easy_teleport-windows.zip"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def make_variant(original, key, save_mode):
    patched = teleport_mod.build(original, key, 0, save_mode)
    difference = bytes(before != after for before, after in zip(original, patched))
    writes = [
        [run.start(), patched[run.start():run.end()].hex()]
        for run in re.finditer(b"\x01+", difference)
    ]
    return {"sha256": sha256(patched), "writes": writes, "append": patched[len(original):].hex()}


def make_manifest(original):
    return {
        "format": 2,
        "source_size": len(original),
        "source_sha256": teleport_mod.SOURCE_SHA256,
        "signature": teleport_mod.MOD_SIGNATURE.hex(),
        "variants": {
            mode: {key: make_variant(original, key, mode) for key in (*teleport_mod.KEYS, "NONE")}
            for mode in teleport_mod.SAVE_MODES
        },
    }


def write_package(destination, original):
    manifest = json.dumps(make_manifest(original), separators=(",", ":"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w") as package:
        for name in PACKAGE_FILES:
            data = (ROOT / "distribution" / name).read_text(encoding="utf-8")
            encoding = "utf-8-sig" if name.endswith((".txt", ".ps1")) else "ascii"
            package.writestr(zipfile.ZipInfo(name), data.replace("\n", "\r\n").encode(encoding),
                             zipfile.ZIP_DEFLATED)
        package.writestr(zipfile.ZipInfo("teleport-patch.json"), manifest, zipfile.ZIP_DEFLATED)

    checksum = sha256(destination.read_bytes())
    destination.with_suffix(".zip.sha256").write_text(f"{checksum}  {destination.name}\n", encoding="ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "th165.exe")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "release")
    args = parser.parse_args()

    destination = args.output_dir / ZIP_NAME
    try:
        write_package(destination, args.source.read_bytes())
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Created {destination}")


if __name__ == "__main__":
    main()
