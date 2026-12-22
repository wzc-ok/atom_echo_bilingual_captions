# Third-party notices and release review

This file records the external components referenced by the ATOM Translate source snapshot. It does not replace the license text supplied by each upstream project. Before a public release, review the exact version, license, attribution, and redistribution terms for every component and add the applicable license texts to the release materials.

## Application dependencies

The locked Python dependencies are listed in `requirements-lock.txt`. Important runtime components include PySide6, pyserial, FunASR ONNX, sherpa-onnx, CTranslate2, transformers, sentencepiece, protobuf, NumPy, SciPy, soundfile, and Windows Runtime Bluetooth bindings. Their upstream license files remain authoritative.

## Speech and translation models

- FunASR and Paraformer resources are fetched by `scripts/prepare_models.py` from ModelScope.
- SenseVoice review files are fetched from the pinned sherpa-onnx model release.
- Keyword resources are fetched from the sherpa-onnx release repository.
- Chinese-to-English translation uses the pinned Helsinki-NLP/opus-mt-zh-en revision.
- English-to-Chinese translation uses the pinned Helsinki-NLP/opus-mt-en-zh revision.

Model weights are excluded from this repository. Do not redistribute a prepared model directory until the model card and license for every downloaded file have been reviewed.

## Hardware and firmware references

- [M5Stack ATOM ECHO](https://github.com/m5stack/ATOM-ECHO) provides the hardware reference and related upstream firmware material.
- [Espressif documentation](https://docs.espressif.com/projects/esp-idf/en/latest/) provides the ESP-IDF framework reference.
- [PlatformIO](https://platformio.org/) and the pinned pioarduino platform package provide the firmware build integration.

The firmware in this repository is a custom application for the ATOM ECHO audio path. It should not be described as an unmodified copy of the upstream hardware project.

## Cloud protocol files

`desktop/doubao_ast.proto` and the generated `desktop/doubao_ast_pb2.py` implement the message subset used by the cloud integration. Confirm the provider's protocol documentation and redistribution terms before publishing these files as part of a public repository.

## M5 product catalog data

`config/m5-products.json` and related alias files contain product naming data collected from M5Stack product documentation, store pages, and a pinned historical catalog source. Review the terms of each source before treating the catalog as a redistributable dataset. `scripts/update_m5_catalog.py` documents the refresh path.

## Project license

The custom application and firmware code in this repository use the MIT License in the root `LICENSE` file. That license does not cover third-party dependencies, model weights, vendor protocols, or catalog data.

