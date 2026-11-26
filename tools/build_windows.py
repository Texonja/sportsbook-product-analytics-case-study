"""Build a portable Windows x64 distribution using the active Python 3.12 environment."""
from __future__ import annotations
import argparse
import hashlib
import json
from importlib import metadata
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXCLUDE = {".git", ".venv", ".runtime", ".run", "__pycache__", ".pytest_cache", ".env", "secrets.toml"}
RUNTIME_ROOTS = ("streamlit", "duckdb", "plotly", "scipy")


def runtime_distributions():
    """Resolve installed runtime dependencies; never copy the developer environment."""
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    selected = {}
    pending = list(RUNTIME_ROOTS)
    while pending:
        name = canonicalize_name(pending.pop())
        if name in selected:
            continue
        dist = metadata.distribution(name)
        selected[name] = dist
        for raw in dist.requires or ():
            req = Requirement(raw)
            if req.marker and not req.marker.evaluate({"extra": ""}):
                continue
            installed = metadata.version(req.name)
            if req.specifier and installed not in req.specifier:
                raise RuntimeError(f"Incompatible dependency: {raw}; installed {installed}")
            pending.append(req.name)
    return selected


def copy_runtime_packages(packages, target):
    distributions = runtime_distributions()
    omitted = {"tests", "test", "__pycache__", ".agents"}
    for name, dist in sorted(distributions.items()):
        if not dist.files:
            raise RuntimeError(f"Missing package file manifest: {name}")
        for relative in dist.files:
            file = Path(dist.locate_file(relative)).resolve()
            if not file.is_relative_to(packages.resolve()):
                continue  # console scripts are not needed by the portable runtime
            relative = file.relative_to(packages.resolve())
            if any(p in omitted for p in relative.parts) or file.suffix in {".pyc", ".pyo"}:
                continue
            if file.is_file():
                destination = target / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file, destination)
    return {name: dist.version for name, dist in sorted(distributions.items())}


def copy_tree(source, target, extra=()):
    shutil.copytree(source, target, ignore=shutil.ignore_patterns(*(EXCLUDE | set(extra))))


def archive(folder, path):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for file in sorted(folder.rglob("*")):
            if file.is_file() and not any(p in EXCLUDE - {".runtime"} for p in file.relative_to(folder).parts):
                bundle.write(file, file.relative_to(folder.parent))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New folder; an existing folder is never overwritten.")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12):
        parser.error("Build on Windows x64 with the tested Python 3.12 environment.")
    import struct
    if struct.calcsize("P") != 8:
        parser.error("Use a 64-bit Python.")
    output = args.output.resolve()
    if output.exists():
        parser.error("Output already exists; choose a fresh folder.")
    if output == ROOT or ROOT in output.parents:
        parser.error("Build outside the source repository.")
    base = Path(sys.base_prefix)
    packages = Path(sys.prefix) / "Lib" / "site-packages"
    output.mkdir(parents=True)
    internal = output / "_internal"
    internal.mkdir()
    for name in ("app.py", "launcher.py", "run_server.py"):
        shutil.copy2(ROOT / name, internal / name)
    for name in ("sportsbook_lab", "data", ".streamlit", "docs", "reports"):
        copy_tree(ROOT / name, internal / name)
    runtime = internal / ".runtime"
    runtime.mkdir()
    for file in base.iterdir():
        if file.is_file() and (file.suffix.lower() in {".exe", ".dll", ".txt"}):
            shutil.copy2(file, runtime / file.name)
    copy_tree(base / "Lib", runtime / "Lib", {"site-packages", "test", "idlelib", "ensurepip"})
    copy_tree(base / "DLLs", runtime / "DLLs")
    versions = copy_runtime_packages(packages, runtime / "Lib" / "site-packages")
    (output / "RUNTIME-VERSIONS.json").write_text(json.dumps(versions, indent=2), encoding="utf-8")
    # Isolate from machine registry, PYTHONPATH, and other installed Pythons.
    (runtime / "python312._pth").write_text("Lib\nDLLs\nLib/site-packages\n..\nimport site\n", encoding="utf-8")
    # The batch file is a build output. Only its source template lives in Git.
    batch = (ROOT / "tools" / "start_windows.cmd.in").read_text(encoding="ascii")
    (output / "START_APP.bat").write_text(batch, encoding="ascii", newline="\r\n")
    (output / "README.md").write_text(
        "# Sportsbook Product Analytics Lab v1.1\n\n"
        "Raspakujte ceo ZIP, a zatim dvaput kliknite **START_APP.bat**. "
        "Sačekajte da se završi provera pokretanja; prvo pokretanje može trajati oko jednog minuta. "
        "Aplikacija će se automatski otvoriti u browseru kada bude spremna.\n\n"
        "Paket već sadrži Python, biblioteke i podatke, pa instalacija i internet nisu potrebni. "
        "Namenjen je za Windows 10/11, 64-bit. Dok koristite aplikaciju, ne zatvarajte prozor koji se otvori zajedno sa browserom.\n\n"
        "Metodologija je dostupna u aplikaciji. Verzija v1.1 donosi plave i narandžaste detalje i pouzdaniju proveru pokretanja.\n",
        encoding="utf-8")
    manifest = {}
    for file in sorted(output.rglob("*")):
        if file.is_file():
            # Leave room for the user's extraction directory on Windows.
            if len(str(file.relative_to(output.parent))) > 165:
                raise RuntimeError(f"Portable path is too long: {file.relative_to(output.parent)}")
            manifest[file.relative_to(output).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    (output / "PACKAGE-SHA256.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    archive(output, output.with_suffix(".zip"))
    print(f"Built {output.with_suffix('.zip')} ({len(manifest):,} files)")


if __name__ == "__main__":
    main()
