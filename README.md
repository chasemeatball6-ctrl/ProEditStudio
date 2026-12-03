# ProEdit Studio

ProEdit Studio is a Windows desktop video editor with local AI captions. It is written in
Python with PySide6 (Qt), uses FFmpeg (with NVENC) and PyAV (with NVDEC), and runs captions
locally with Whisper through faster-whisper/CTranslate2. It ships as one
`PROEDIT_STUDIO.exe` and needs no installation.

- **For users:** read [docs/USER_GUIDE.md](docs/USER_GUIDE.md). It is also under **Help → User Guide** in the app.
- **For developers:** read on.

---

## Build the exe on Windows

You need Windows 10 or 11 (64-bit) and **Python 3.11–3.13 (64-bit)** from python.org. When installing
Python, tick *Add python.exe to PATH*.

```bat
build.bat
```

The script does the following:
- creates `.venv`;
- installs `requirements-dev.txt`;
- runs the engine tests;
- runs PyInstaller with `proedit_studio.spec`.

The result is **`dist\PROEDIT_STUDIO.exe`**, a single file of roughly 400–600 MB that runs on any
Windows 10/11 x64 PC without Python.

| Variant | Command | Notes |
|---|---|---|
| Single-file exe | `build.bat` | Unpacks to `%TEMP%` on each start (about 5–15 s) |
| Folder build | `build.bat onedir` | `dist\PROEDIT_STUDIO\PROEDIT_STUDIO.exe`; starts instantly. Zip the folder to ship it. |

An exe can't be cross-compiled from Linux or macOS; PyInstaller has to run on Windows.
`.github/workflows/build-windows.yml` does this on a GitHub Windows runner and uploads the exe as
an artifact.

### Run from source

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Useful flags:
- `python main.py --redetect` reruns hardware detection.
- `python main.py project.pep` opens a project.
- Set `PROEDIT_HOME=D:\somewhere` to keep settings, cache and models in another folder (portable mode).

### Tests

```bat
pip install -r requirements-dev.txt
set QT_QPA_PLATFORM=offscreen
python -m pytest tests -q
```

The tests are in two files:
- **`tests/test_engine.py`** checks media probing, every edit operation, keyframes, all 30 effects,
  chroma key, transitions, titles and captions, the audio DSP and mixer, nested sequences, undo,
  project I/O, LUTs, SRT/VTT, real exports to MP4/MOV/MKV/WebM/AVI, and the AI analysis
  (silence, scenes, stabilisation, sync, speakers).
- **`tests/test_ui.py`** drives the real main window: import, razor and trim, playback, every panel,
  captions (with a stub Whisper model), caption retiming, templates, keyframe easing, export and save.
  It writes screenshots to `build/screenshots`.

---

## Architecture

```
main.py                  splash, logging, crash dialog, hardware detection, CUDA DLL registration
proedit/
  paths.py settings.py   %APPDATA%\ProEditStudio layout, SQLite settings + probe cache
  hardware.py            GPU/VRAM/RAM/CPU, real NVENC + NVDEC + CUDA tests -> cache/preview/proxy policy
  ffmpeg_util.py         locate bundled ffmpeg.exe, encoder self-test, no-console subprocesses
  core/
    model.py             Project > Sequence > Track > Clip dataclasses; keyframable params {"v","k"}
    edit_ops.py          split, trims, ripple/roll, speed, reverse, freeze, nest, multicam, gaps …
    undo.py              snapshot undo/redo (unlimited, merged slider edits)
    project_io.py        atomic .pep save (+.bak), autosave/backups, crash recovery, relink, templates
  media/                 probe, VideoDecoder (seek + LRU frame cache, NVDEC), image/SVG/GIF, audio cache, proxies
  render/
    compositor.py        ONE renderer for preview and export (WYSIWYG): tracks, blend modes,
                         transforms, transitions, nested/multicam, titles, captions
    effects.py lut.py transitions.py
  captions/              caption layout and animation (karaoke, pop, bounce, typewriter …), SRT/VTT
  audio/                 DSP (EQ, compressor, limiter, gate, noise reduction, voice), mixer + ducking
  export/exporter.py     raw frames piped to ffmpeg (NVENC or CPU), presets, background jobs
  ai/
    model_manager.py     download/verify/delete models; CUDA pack from PyPI
    transcribe.py        faster-whisper (CUDA fp16, falls back to CPU int8), word timings, speakers
    segmentation.py      U2-Net background removal (ONNX Runtime CUDA/DirectML/CPU)
    analysis.py          silence, scenes, highlights, stabilisation, tracking, reframe, sync, suggestions
  ui/                    main window, docks, timeline, preview, inspector, panels, dialogs, theme
```

**How the pieces work:**

- **Playback.** A render thread works on a snapshot of the project and reads ahead while playing.
  When scrubbing, only the newest request is rendered. Audio plays through `QAudioSink`, and the
  audio clock drives the video.
- **Memory.** The frame cache is limited to the budget chosen from your RAM. If system RAM gets low,
  the cache is emptied. Audio is decoded once to `.npy` and memory-mapped.
- **Stability.**
  - Every long job (import, AI, export) runs on a worker thread.
  - Exceptions are logged and shown in a dialog instead of crashing.
  - The project autosaves, and recovery is offered after a crash.
  - Exports render from a copy of the project, so you can keep editing.

### GPU use (RTX 5070 Ti)

| Work | Where it runs |
|---|---|
| Video decoding | NVDEC (CUDA hwaccel in PyAV), falling back to CPU |
| Export encoding | NVENC H.264, HEVC or AV1, tested at start-up, falling back to x264/x265/SVT-AV1 |
| Captions (Whisper) | CUDA float16 via CTranslate2, after the in-app CUDA pack is installed; otherwise CPU int8 |
| Background removal | ONNX Runtime CUDA, then DirectML, then CPU |
| Compositing and effects | CPU (NumPy/OpenCV, multi-threaded) |

## Known limitations

- **Effects and compositing run on the CPU, not the GPU.** 4K multi-layer timelines with heavy
  effects need a lower preview quality or proxies to play in real time. Export is unaffected,
  since it renders every frame.
- **Speaker labels are approximate.** They come from clustering voice features, not a diarisation model.
- **Background removal is per-frame** with U2-Net. It is good for people, but edges are softer than
  in dedicated rotoscoping tools.
- **AI models and the CUDA pack are downloaded inside the app** (about 2–5 GB in total for the
  recommended setup). They are not inside the exe.
- **Speed changes shift the pitch.** There is no pitch-preserving time-stretch yet.
- **The exe is unsigned**, so Windows SmartScreen will warn on first run.
