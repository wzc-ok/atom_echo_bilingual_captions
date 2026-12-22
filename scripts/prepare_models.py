"""Fetch the pinned ONNX weights and install a local CTranslate2 translation model."""

import argparse
import hashlib
import shutil
import tarfile
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"
SOURCES = {
    "asr": (
        "speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online-onnx",
        "v2.0.5",
        {
            "am.mvn": "29b3c740a2c0cfc6b308126d31d7f265fa2be74f3bb095cd2f143ea970896ae5",
            "config.yaml": "35e6bf41f8c7eaf9a0f787af7fdc8fc5ed75fa8009ade7d3c2f3ef5bce20c648",
            "decoder_quant.onnx": "873d21ee80c7345bfc27944b843699fe16bba021fd020747d38aef2dfc103681",
            "model_quant.onnx": "dd4121cf45102018c26f9256f0b862df416edfcd06b0863ef4ce378a63c7d5e2",
            "tokens.json": "2b20c2b12572d682afff84ce1c8d560f67b8b32a4c1f21567411d141ed352127",
        },
    ),
    "vad": (
        "speech_fsmn_vad_zh-cn-16k-common-onnx",
        "v2.0.6",
        {
            "am.mvn": "6820fef9687708c4fc3fab2530179c8fcea6262daa25514380056cd8f6eb1754",
            "config.yaml": "2ef334f2d7776edd86ed696296774f87550206c256bfabc597872ad861831589",
            "model_quant.onnx": "5289eb2aa3c9af2d7a4284bcfa7c3ceb81d360814ed4203239b6c5d0569da8a1",
        },
    ),
}


def fetch(entry):
    dest, url, digest = entry
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        with dest.open("rb") as data:
            if hashlib.file_digest(data, "sha256").hexdigest() == digest:
                return
    temp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=90) as response, temp.open("wb") as out:
        shutil.copyfileobj(response, out)
    with temp.open("rb") as data:
        if hashlib.file_digest(data, "sha256").hexdigest() != digest:
            raise ValueError(f"Checksum mismatch: {dest.name}")
    temp.replace(dest)
    print(dest.name, flush=True)


KEYWORD_STEM = "epoch-13-avg-2-chunk-16-left-64"
KEYWORD_FILES = {
    f"encoder-{KEYWORD_STEM}.int8.onnx": "408bbd740838c42d5bf6d1c5b80b3c88b616c7860b92d980328b5b068c76ae48",
    f"decoder-{KEYWORD_STEM}.onnx": "63a22dd60f40fff082ac3e09afa507f6787da36df76ded2fbe145fa233e22c21",
    f"joiner-{KEYWORD_STEM}.int8.onnx": "190d4067b4cc20b72a42a1916e69d92052000fb7051a427ebb1bc72a69207dc1",
    "tokens.txt": "2d3f32311f9b692b964da3c90e830258d3e78e013cb0c992dbfb15cd5a1a71b0",
}
REVIEW_FILES = {
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
    "LICENSE": "221c6df10b0931a5629adad671ea48fb7747e034c414b6d2bfa275bc3dd4ea17",
    "README.md": "763991a00edaea534ab36bf1b7cf89e61e911666dcfabbba71f91f9f7c593a63",
}
TRANSLATION_FILES = ("model.bin", "source.spm", "target.spm", "config.json", "shared_vocabulary.json")
TRANSLATION_SOURCES = {
    "translation-int8": ("Helsinki-NLP/opus-mt-zh-en", "cf109095479db38d6df799875e34039d4938aaa6"),
    "translation-en-zh": ("Helsinki-NLP/opus-mt-en-zh", "408d9bc410a388e1d9aef112a2daba955b945255"),
}


def prepare_keywords():
    name = "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"
    url = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{name}.tar.bz2"
    dest = MODELS / "keywords"
    dest.mkdir(exist_ok=True)
    missing = [f for f, sha in KEYWORD_FILES.items()
               if not (dest / f).is_file() or hashlib.sha256((dest / f).read_bytes()).hexdigest() != sha]
    if not missing:
        return
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        archive = Path(tmp) / "model.tar.bz2"
        fetch((archive, url, "68447f4fbc67e70eee3a93961f36e81e98f47aef73ce7e7ca00885c6cd3616a6"))
        with tarfile.open(archive) as package:
            for f in missing:
                data = package.extractfile(f"{name}/{f}").read()
                if hashlib.sha256(data).hexdigest() != KEYWORD_FILES[f]:
                    raise ValueError(f"Checksum mismatch: {f}")
                staged = Path(tmp) / f
                staged.write_bytes(data)
                staged.replace(dest / f)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--translation-cache",
        type=Path,
        help="Directory with the prepared translation-int8 and translation-source folders",
    )
    args = parser.parse_args()
    entries = []
    for name, (repo, revision, files) in SOURCES.items():
        for file, sha in files.items():
            url = f"https://www.modelscope.cn/models/iic/{repo}/resolve/{revision}/{file}"
            entries.append((MODELS / name / file, url, sha))
    review_url = ("https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
                  "/resolve/2365baeacb507f821a0c8120fcee3d484dba7a07/")
    for filename, sha in REVIEW_FILES.items():
        entries.append((MODELS / "sensevoice" / filename, review_url + filename, sha))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(fetch, entries))
    prepare_keywords()
    dest = MODELS / "translation-int8"
    dest.mkdir(exist_ok=True)
    if args.translation_cache:
        for filename in ["model.bin", "config.json", "shared_vocabulary.json"]:
            shutil.copy2(
                args.translation_cache / "translation-int8" / filename, dest / filename
            )
        for filename in ["source.spm", "target.spm"]:
            shutil.copy2(
                args.translation_cache / "translation-source" / filename,
                dest / filename,
            )
    for folder, (repo, revision) in TRANSLATION_SOURCES.items():
        dest = MODELS / folder
        if folder == "translation-int8" and args.translation_cache:
            continue
        if all((dest / name).is_file() for name in TRANSLATION_FILES):
            continue
        from huggingface_hub import snapshot_download
        from ctranslate2.converters import TransformersConverter

        source = snapshot_download(
            repo,
            revision=revision,
            allow_patterns=["*.json", "*.spm", "pytorch_model.bin"],
        )
        dest.mkdir(exist_ok=True)
        TransformersConverter(source, copy_files=["source.spm", "target.spm"]).convert(
            str(dest), quantization="int8", force=True
        )


if __name__ == "__main__":
    main()
