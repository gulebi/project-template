"""Download the official browser renderer and SVG font data; no npm is needed."""
from pathlib import Path, PurePosixPath
from urllib.request import urlopen
import base64
import hashlib
import io
import json
import tarfile

VERSION = "4.1.3"
ROOT = Path(__file__).resolve().parents[2]


def package(name):
    url = "https://registry.npmjs.org/" + name.replace("/", "%2f") + "/" + VERSION
    with urlopen(url, timeout=60) as response:
        metadata = json.load(response)
    with urlopen(metadata["dist"]["tarball"], timeout=60) as response:
        archive = response.read()
    expected = metadata["dist"]["integrity"].removeprefix("sha512-")
    actual = base64.b64encode(hashlib.sha512(archive).digest()).decode()
    if actual != expected:
        raise ValueError(f"Package integrity mismatch: {name}")
    return metadata, archive


def main():
    runtime = ROOT / "tooling/articles/vendor/mathjax"
    provenance = []
    for name, destination in [("mathjax", runtime), ("@mathjax/mathjax-newcm-font", runtime / "fonts" / "mathjax-newcm-font")]:
        metadata, archive = package(name)
        count = 0
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as files:
            for member in files.getmembers():
                if not member.isfile():
                    continue
                relative = PurePosixPath(member.name).relative_to("package")
                filename = relative.as_posix()
                legal = relative.name in ("LICENSE", "LICENSE.txt", "NOTICE", "OFL.txt")
                selected = filename == "mml-svg.js" if name == "mathjax" else filename.startswith("svg/") or filename in ("svg.js", "package.json")
                if not legal and not selected:
                    continue
                target = (destination / Path(filename)).resolve()
                if not target.is_relative_to(destination.resolve()):
                    raise ValueError("Invalid archive path")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(files.extractfile(member).read())
                count += 1
        provenance.append({"name": name, "version": VERSION, "source": metadata["dist"]["tarball"], "integrity": metadata["dist"]["integrity"]})
        print(f"Downloaded {name} {VERSION}: {count} runtime files", flush=True)
    (runtime / "VERSION.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
