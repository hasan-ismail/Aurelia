# Aurelia Voice (npu-dictate)

Live, fully local dictation for Windows. Press a hotkey, talk, and your words are typed into
whatever has the keyboard focus — Google Docs, Notepad, a chat box. Speech recognition is
[Whisper](https://github.com/openai/whisper) running on the Intel NPU through
[OpenVINO GenAI](https://github.com/openvinotoolkit/openvino.genai).

It's a module of [Aurelia](../README.md): Aurelia starts it, stops it, and shows its settings on
the **Voice typing** page. It also runs on its own.

- **Private.** Everything stays on the machine: no network, and no audio is saved unless you
  switch on *Debug: save audio*.
- **Never corrects itself.** A word is typed only once it has stopped changing. Text that might
  still change is shown in the overlay, never typed.
- **Never steals focus.** The overlay can be clicked and dragged without taking the keyboard from
  the window you're dictating into.

## Setup

You need Windows 11, Python 3.10 or newer, and ideally an Intel Core Ultra with an NPU (it also
runs on an Intel GPU or the CPU). From this folder, in PowerShell:

```powershell
.\tools\setup.ps1
```

That one script, which is safe to run again:

1. creates a Python venv at `C:\npu\npu-env`,
2. installs the pinned packages from `requirements.txt` (OpenVINO, PySide6, sounddevice, ONNX
   Runtime — about 200 MB; never PyTorch),
3. downloads the Silero VAD model (2 MB, MIT) into `npu_dictate\assets`,
4. downloads Intel's pre-converted `whisper-base-int8` model (85 MB) to `C:\npu\whisper-base-int8`,
5. creates the NPU compile cache at `C:\npu\npu_cache`.

More models: `.\tools\setup.ps1 -Models whisper-base-int8, whisper-small-int8`. Any of Intel's
`OpenVINO/<name>-ov` repositories on Hugging Face works.

## Running it

**In Aurelia:** Settings → *Voice typing* → turn it on. Aurelia keeps it running in the
background and stops it when you quit.

**On its own** (from this folder — `-m npu_dictate` only works from here):

```powershell
C:\npu\npu-env\Scripts\pythonw.exe -m npu_dictate
```

`--console` transcribes the live microphone into the console instead of typing (handy for
checking the mic); `--debug` logs more.

## Using it

1. Click into a text box and press **Ctrl + Alt + V**.
2. The overlay appears at the bottom of the screen with a level meter. Talk. Committed words are
   typed about a second after you say them; the grey tail in the overlay is the guess that may
   still change.
3. Pause and the sentence finishes. Press **Ctrl + Alt + V** again, or click **✕**, to stop.

If you click into another window mid-sentence, typing pauses (the overlay turns amber) and resumes
when you click back. Text never goes to a window you didn't start dictating into.

The first launch compiles the model for the NPU (about 20 s for base, a minute for small); after
that it loads from the cache in a second or two. After 15 minutes without dictation the model is
unloaded to free memory; the next press loads it again while it already records, so nothing you
say is lost.

The tray icon (a snowflake, or a jellyfish with Aurelia's Jellyfish theme) has the menu: start and
stop, model, device (NPU / GPU / CPU), microphone, language, leading space, settings, debug audio,
and quit.

> Ctrl + Alt + V is *Paste Special* in Microsoft Office. While Aurelia Voice runs, the hotkey wins;
> pick another one in Aurelia's settings if you use Paste Special.

## Settings

`%APPDATA%\npu-dictate\config.json`, created on first run. Aurelia edits it for you.

| Key | Default | Meaning |
|---|---|---|
| `hotkey` | `"ctrl+alt+v"` | Start/stop dictation, e.g. `"ctrl+alt+space"`, `"win+shift+d"` |
| `model_dir` | `C:\npu\whisper-base-int8` | The Whisper model folder |
| `models_root` | `C:\npu` | Where the Model menu looks for models |
| `device` | `"NPU"` | `NPU`, `GPU` or `CPU` |
| `cache_dir` | `C:\npu\npu_cache` | Compiled-model cache (makes loads fast) |
| `language` | `"en"` | A language code, or `null` to detect it |
| `mic_device` | `null` | Microphone name, or `null` for the Windows default |
| `silence_ms` | `700` | How long a pause ends a phrase |
| `partial_interval_ms` | `400` | How often the phrase in progress is re-transcribed |
| `type_delay_ms` | `8` | Pause between typed words (Google Docs drops huge bursts) |
| `leading_space` | `true` | Start each session with a space |
| `fix_mid_sentence_caps` | `true` | Lowercase Whisper's capital when a phrase continues a sentence |
| `hallucination_phrases` | `["Thank you.", …]` | Results thrown away when that's all Whisper heard |
| `debug_save_audio` | `false` | Save each phrase to `logs\audio\` |
| `overlay_pos` | `null` | Where you dragged the overlay, per screen size |
| `show_splash_on_launch` | `true` | Show the loading overlay at startup (otherwise a "Ready" toast) |
| `idle_unload_minutes` | `15` | Unload the model after this long unused; `0` = never |
| `theme` | `"auto"` | `auto` (Jellyfish when Aurelia uses it), `ice` or `jellyfish` |

## Performance (Core Ultra X9 388H)

One pass over the phrase so far, from `tools\bench.py`; partial passes run every 400 ms, so
anything well under that keeps up.

| Model | Device | First NPU compile | Cached load | 3 s | 10 s | 25 s |
|---|---|---|---|---|---|---|
| whisper-base-int8 | NPU | 19 s | 0.8 s | 50 ms | 86 ms | 208 ms |
| whisper-base-int8 | GPU | | 1.6 s | 65 ms | 110 ms | 313 ms |
| whisper-base-int8 | CPU | | 0.8 s | 197 ms | 296 ms | 432 ms |
| whisper-small-int8 | NPU | 54 s | 1.9 s | 119 ms | 192 ms | 421 ms |
| whisper-small-int8 | GPU | | 1.3 s | 207 ms | 276 ms | 507 ms |
| whisper-small-int8 | CPU | | 1.9 s | 742 ms | 875 ms | 1265 ms |

End to end on the NPU (`tools\simulate.py --measure`, real-time playback, words typed after each
one ends):

| Model | Clip | Word error rate | Mean delay | p90 | Worst | Within 1.5 s |
|---|---|---|---|---|---|---|
| whisper-base-int8 | 60 s, 159 words | 0.0 % | 0.63 s | 0.92 s | 1.19 s | 100 % |
| whisper-small-int8 | 60 s, 159 words | 0.0 % | 0.72 s | 0.99 s | 1.30 s | 100 % |
| whisper-base-int8 | 29 s, 76 words | 1.3 % | 0.67 s | 0.98 s | 1.19 s | 100 % |

Base is the default: on clear speech it is as accurate as small, quicker, and lighter on power.
Small is one click away (tray → Model) for accents, noise or unusual words.

## Tools

| Script | What it does |
|---|---|
| `tools\setup.ps1` | Builds everything above |
| `tools\make_test_audio.ps1` | Writes spoken test clips with Windows' offline voices (`C:\npu\testaudio`) |
| `tools\simulate.py clip.wav [--measure]` | Streams a clip through the real pipeline at real-time speed and prints commits; `--measure` adds latency and accuracy |
| `tools\bench.py` | Latency per model and device |
| `tools\overlay_preview.py` | Renders every overlay state, in both themes, to one PNG |
| `tools\e2e_check.py` | Drives the real app like Aurelia does and types into a test window |
| `tools\typer_check.py` | Checks keystroke injection, focus locking and the hotkey on the real desktop |

## Tests

```powershell
C:\npu\npu-env\Scripts\python.exe -m pytest
```

Unit tests cover the stabilizer, the text joiner, hotkey parsing, the segmenter, segment ordering
and the hallucination guard, the config file, the theme, and that the app never imports PyTorch,
transformers, optimum or nncf (`tests\test_no_heavy_imports.py`).

### By hand

- [ ] Notepad: dictate two sentences with a pause between them.
- [ ] Google Docs in Chrome: same; nothing dropped, no stray formatting (no Ctrl shortcuts fired).
- [ ] Chrome's address bar, and a Discord message box.
- [ ] An elevated PowerShell: the overlay says "Can't type into this window (elevated?)".
- [ ] Click and drag the overlay mid-sentence: typing carries on in the document.
- [ ] Click into another window mid-sentence: typing pauses, amber overlay; click back: it resumes.
- [ ] First launch with an empty `C:\npu\npu_cache`: splash says "First-time NPU compile", counts
      seconds, shimmers, then "Ready" and fades.
- [ ] Set `idle_unload_minutes` to 1, wait a minute, press the hotkey and talk at once: the loading
      overlay shows, then Ready, and the words said during loading are typed.
- [ ] Point `model_dir` at an empty folder: error overlay and toast, app keeps running; tray offers
      Retry and Switch to GPU.
- [ ] In Aurelia: voice typing on/off starts/stops it; flyouts off with voice on, and the reverse.

## Logs

`%APPDATA%\npu-dictate\logs\npu-dictate.log` — model loads (with memory use), each phrase and how
long it took, and full error details. Aurelia's side of the conversation is in
`%LOCALAPPDATA%\Aurelia\voice-host.log`.

## License

GNU Affero General Public License v3.0 or later, like the rest of Aurelia. Silero VAD is MIT;
OpenVINO and the Whisper models (as published on Hugging Face) are Apache-2.0. See
[NOTICE.md](../NOTICE.md) for every component and its licence.
