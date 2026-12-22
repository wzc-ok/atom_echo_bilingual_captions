# ATOM ECHO Bilingual Captions

ATOM Translate is a Windows desktop application and ATOM ECHO firmware project for real-time speech captions. It receives 16 kHz mono PCM audio from an M5Stack ATOM ECHO over Bluetooth SPP, performs speech recognition and translation, and displays captions in a desktop window and an always-on-top overlay.

The application supports Chinese-to-English and English-to-Chinese translation, Chinese and English user-interface text, local processing, cloud processing, and a hybrid local-plus-cloud mode. A WAV replay path is available for development without connected hardware.

## Project boundaries

The desktop and firmware code in this repository are custom application code. The hardware target follows the [M5Stack ATOM ECHO project](https://github.com/m5stack/ATOM-ECHO). The implementation also uses FunASR, sherpa-onnx, CTranslate2, OPUS-MT models, PySide6, pyserial, ESP-IDF, and PlatformIO. Their terms remain separate from the project license.

This source snapshot does not contain model weights, a Python runtime, a portable ZIP, device backups, or generated firmware output. `scripts/prepare_models.py` downloads pinned model files and verifies their SHA-256 digests.

## Documentation

- Chinese documentation path  [README.zh-CN.md](README.zh-CN.md)
- Third-party source and license review notes  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)

## Hardware and software

- Windows x64 for the desktop application
- Python 3.11 for a source checkout
- M5Stack ATOM ECHO or compatible firmware target
- Bluetooth SPP for live audio, or a 16 kHz, 16-bit, mono PCM WAV file for replay
- PlatformIO and the ESP-IDF toolchain for firmware builds
- Network access for the first dependency and model download

## Source setup

Create a virtual environment and install the locked dependencies.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe scripts\prepare_models.py
```

Start the desktop control window with `Start-Captions.cmd`. The launcher uses `.venv` for a source checkout and uses `runtime` when a separately prepared portable package provides one.

The first local start requires the model preparation step. Model files stay outside version control because their size and licenses are managed by their respective providers.

## Controls and modes

- Choose `zh-en` or `en-zh` as the translation direction.
- Switch the control window and subtitle overlay between Chinese and English UI text.
- Select local, cloud, or hybrid processing.
- Refresh the available Windows serial ports before connecting the ATOM ECHO.
- Use the bilingual option to show source and target text together.
- Open a compatible WAV file to exercise the same recognition, translation, and caption pipeline without Bluetooth hardware.
- Cloud modes require the user's own provider credentials. Enter them in the API settings dialog and do not commit them to this repository.

The Bluetooth COM port is assigned by Windows and can differ between computers. Use the port reported by Windows instead of relying on a fixed port number.

The command line direction override is also available.

```powershell
Start-Captions.cmd --direction zh-en
.\.venv\Scripts\python.exe scripts\replay.py path\to\sample.wav --direction en-zh
```

## Firmware

Build the ATOM ECHO firmware with PlatformIO.

```powershell
pio run -d firmware
pio run -d firmware -t upload --upload-port COMxx
```

Replace `COMxx` with the port assigned to the board by the current Windows installation. Stop the desktop caption session before using a serial port for firmware upload or diagnostics.

The firmware captures microphone audio and sends framed PCM data over Classic Bluetooth SPP. The desktop side validates the frame protocol, buffers audio, runs VAD and streaming recognition, and schedules translation and caption updates.

## Replay and tests

Replay a 16 kHz mono WAV file through the desktop pipeline.

```powershell
.\.venv\Scripts\python.exe scripts\replay.py path\to\sample.wav --backend local --direction zh-en
```

Run the automated tests from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The WAV replay path validates desktop processing. It does not emulate Bluetooth transport, microphone noise, Windows device enumeration, or physical ATOM ECHO buttons.

## Model sources

The model preparation script contains pinned revisions and SHA-256 checks for the ASR, VAD, language review, keyword, and OPUS-MT translation resources. Review the upstream model licenses before distributing any prepared model directory. The repository intentionally distributes the fetch script and lock information instead of model weights.

## License status

The custom application and firmware code in this repository are released under the MIT License in `LICENSE`. Third-party dependencies, model weights, vendor protocols, and catalog data retain their own terms as described in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Public release checklist

- Select and add the project license.
- Review third-party notices and model redistribution terms.
- Run the tests and a clean model preparation check.
- Confirm that no credentials, local paths, build outputs, or device backups are staged.
- Build and test the firmware on the target hardware when available.



