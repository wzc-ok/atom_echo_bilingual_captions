"""Build the Windows x64 ZIP from this project's prepared Python 3.11 environment."""
import hashlib
import sys
import sysconfig
import tempfile
from importlib import metadata
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from packaging.requirements import Requirement

from prepare_models import (
    KEYWORD_FILES,
    REVIEW_FILES,
    ROOT,
    SOURCES,
    TRANSLATION_FILES,
    TRANSLATION_SOURCES,
    fetch,
)


OUTPUT = ROOT / "outputs" / "ATOM-Translate-Windows-x64.zip"
CONFIG_FILES = ("cloud-terms.json", "english-profanity.txt", "glossary.json", "m5-product-aliases.json",
                "m5-products.json", "presentation-keywords.txt", "presentation-terms.json")
SAMPLE_URL = "https://isv-data.oss-cn-hangzhou.aliyuncs.com/ics/MaaS/ASR/test_audio/asr_example_zh.wav"
SAMPLE_SHA = "a1bd32dc78493c123f9625a66deee562aed2895f53fbc39f2cca3be7e6f4f20f"


def package_files():
    site = Path(sysconfig.get_path("purelib"))
    base = Path(sys.base_prefix)
    runtime = Path("runtime")
    for name in ("python.exe", "pythonw.exe", "python311.dll", "python3.dll", "LICENSE.txt",
                 "vcruntime140.dll", "vcruntime140_1.dll"):
        yield base / name, runtime / name
    for folder in ("DLLs", "Lib"):
        for path in (base / folder).rglob("*"):
            rel = path.relative_to(base)
            if "site-packages" not in rel.parts and "__pycache__" not in rel.parts and path.is_file():
                yield path, runtime / rel

    # The wheel ships the app-local VC++ libraries. Put them beside python.exe
    # so native dependencies can resolve them before Qt has been imported.
    for path in sorted((site / "PySide6").glob("*140*.dll")):
        if path.name.lower() not in {"vcruntime140.dll", "vcruntime140_1.dll"}:
            yield path, runtime / path.name

    for line in (ROOT / "requirements-lock.txt").read_text("utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        req = Requirement(line)
        if req.marker and not req.marker.evaluate():
            continue
        dist = metadata.distribution(req.name)
        if dist.version not in req.specifier or not dist.files:
            raise ValueError(f"Reinstall requirements-lock.txt: {req.name} {dist.version}")
        for rel in dist.files:
            # Installed command launchers outside site-packages point back to
            # the build machine. Only the application's entry point is needed.
            if ".." in rel.parts or "__pycache__" in rel.parts or rel.suffix == ".pyc":
                continue
            if rel.name in ("direct_url.json", "uv_build.json", "uv_cache.json"):
                continue
            yield site / rel, runtime / "Lib" / "site-packages" / rel

    for name in ("Start-Captions.cmd", "README.md", "requirements-lock.txt"):
        yield ROOT / name, Path(name)
    for path in sorted((ROOT / "desktop").glob("*.py")):
        yield path, path.relative_to(ROOT)
    for name in CONFIG_FILES:
        rel = Path("config") / name
        yield ROOT / rel, rel

    model_groups = {group: files for group, (_, _, files) in SOURCES.items()}
    model_groups.update({"sensevoice": REVIEW_FILES, "keywords": KEYWORD_FILES})
    model_groups.update({folder: TRANSLATION_FILES for folder in TRANSLATION_SOURCES})
    for group, names in model_groups.items():
        for name in names:
            rel = Path("models") / group / name
            yield ROOT / rel, rel
    sample = ROOT / "outputs" / "asr-example.wav"
    fetch((sample, SAMPLE_URL, SAMPLE_SHA))
    yield sample, Path("samples/asr-example.wav")


def main():
    if (sysconfig.get_platform() != "win-amd64" or sys.version_info[:2] != (3, 11)
            or Path(sys.prefix).resolve() != (ROOT / ".venv").resolve()):
        sys.exit(r"Run from the prepared Windows x64 environment: .venv\Scripts\python.exe scripts\build_portable.py")
    OUTPUT.parent.mkdir(exist_ok=True)
    files = {}
    for path, rel in package_files():
        if not path.is_file():
            sys.exit(f"Required package file missing: {path}")
        if rel in files and files[rel] != path:
            sys.exit(f"Duplicate archive destination: {rel}")
        files[rel] = path
    # Publish only a complete archive, including when a previous build exists.
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as tmp:
        staged = Path(tmp) / OUTPUT.name
        print(f"Packing {len(files):,} files...", flush=True)
        with ZipFile(staged, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
            for rel, path in files.items():
                archive.write(path, rel.as_posix())
            # A Windows ._pth file resolves relative to python311.dll and
            # isolates imports from system Python, registry and PYTHONPATH.
            archive.writestr("runtime/python311._pth", ".\nLib\nDLLs\nLib/site-packages\n..\nimport site\n")
        staged.replace(OUTPUT)
    with OUTPUT.open("rb") as stream:
        print(f"{OUTPUT}\n{OUTPUT.stat().st_size:,} bytes\nSHA256 {hashlib.file_digest(stream, 'sha256').hexdigest()}")


if __name__ == "__main__":
    main()
