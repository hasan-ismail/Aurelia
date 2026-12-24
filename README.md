# Aurelia

**Glass flyouts and private voice typing for Windows.**

Aurelia replaces the plain grey popups Windows shows for volume, media and brightness with
translucent glass ones, and types what you say into any app using your PC's own NPU. Use both, or
just the one you want.

[![Build](https://github.com/hasan-ismail/Aurelia/actions/workflows/build.yml/badge.svg)](https://github.com/hasan-ismail/Aurelia/actions/workflows/build.yml)
[![Release](https://img.shields.io/github/v/release/hasan-ismail/Aurelia?logo=github)](https://github.com/hasan-ismail/Aurelia/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/hasan-ismail/Aurelia/total?logo=github)](https://github.com/hasan-ismail/Aurelia/releases)
[![License](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

| Glass flyouts | Voice typing |
|:-:|:-:|
| ![Volume and media flyout](docs/images/themes/jellyfish.png) | ![Voice typing overlay](docs/images/voice-overlay.png) |
| Press a volume, media or brightness key | Press **Ctrl + Alt + V** and talk |

## New in 0.18

- **Voice typing** that runs entirely on your PC
- **A redesigned settings window**, with a description for every option
- **Separate switches** for flyouts and voice typing
- **One brightness slider** that moves all your screens together
- **Shutdown fix** (0.17.1): Aurelia no longer blocks Windows from restarting or shutting down

The full list is in the [changelog](CHANGELOG.md).

## Install

Download the latest build from the [Releases page](https://github.com/hasan-ismail/Aurelia/releases/latest).

| | |
| --- | --- |
| **Installer** (recommended) | `Aurelia-Setup-x64.exe`: no admin prompt, Start Menu entry, optional start with Windows, clean uninstall |
| **Portable** | `Aurelia-portable-win-x64.zip`: unzip and run |
| **ARM devices** | The `arm64` builds (Snapdragon laptops). Flyouts only; voice typing needs an x64 PC |

You don't need to install .NET or a certificate. The builds aren't code-signed, so Windows
SmartScreen may ask you to confirm the first time.

Aurelia lives in your system tray. Double-click the icon for settings. The flyouts need Windows 10
1809 or newer, or Windows 11.

## Voice typing

Click into any text box, press **Ctrl + Alt + V** and talk. Press it again to finish.

![The voice overlay in its Ice and Jellyfish looks](docs/images/voice-looks.png)

- **Private.** Speech is recognised on your PC by Whisper, through OpenVINO. Your audio is never
  sent anywhere, and isn't saved unless you turn on the debug option.
- **Fast.** On a Core Ultra X9 388H, words are typed about 0.6 seconds after you say them.
- **Never rewrites itself.** A word is typed only once it has stopped changing. The overlay shows
  the words still being worked out in grey.
- **Stays out of the way.** The overlay never takes the keyboard from the app you're typing into.
  If you switch windows, typing pauses until you come back.
- **Doesn't lose your first words.** The speech model unloads when idle to free memory. When you
  start again, Aurelia records while it reloads.
- **Yours to set up.** Choose the shortcut, microphone, language, speech model and overlay look.

### Setting it up

Voice typing is off until you turn it on, and needs a one-time setup:

1. Install 64-bit [Python](https://www.python.org/downloads/windows/) 3.10 or newer (tested with 3.14).
2. In Aurelia, open **Settings → Voice typing**, turn it on and choose **Run setup**. This downloads
   the Python packages and the speech model.
3. The first start prepares the model for your NPU, which took about 20 seconds on our test PC.

It's made for Windows 11 on Intel Core Ultra PCs with an NPU, and can also run on an Intel GPU or
the CPU. Settings, benchmarks and troubleshooting are in the [voice typing guide](npu-dictate/README.md).

> Ctrl + Alt + V is Paste Special in Microsoft Office. Pick another shortcut in Settings if you use it.

## Flyouts

- **Volume**: a real slider. Click the icon to mute, scroll to adjust
- **Media**: play/pause, next/previous, shuffle, repeat, stop, and a working seek bar
- **Brightness**: one slider for the laptop screen and the external monitors that support it
- **Airplane mode**
- **Lock keys**: Caps Lock, Num Lock, Scroll Lock and Insert/Overtype

![Lock keys](docs/images/lockkeys.png)

You can drag the flyout anywhere, choose its monitor, and set how long it stays. Each module has its
own switch. Turn flyouts off, or quit Aurelia, and Windows shows its own again.

Media controls depend on what the playing app reports to Windows, so some apps offer fewer buttons
than others. There's no flyout for keyboard backlight or the Fn key, because the laptop's own driver
handles those and apps can't see them.

## Themes

Ten built-in looks, each setting an accent colour, how solid the glass is, how round the corners
are, and light or dark. Pick one, then change anything you like.

| | | |
|:-:|:-:|:-:|
| **Classic** | **Frost** | **Midnight** |
| ![Classic](docs/images/themes/classic.png) | ![Frost](docs/images/themes/frost.png) | ![Midnight](docs/images/themes/midnight.png) |
| **Aurora** | **Ember** | **Nord** |
| ![Aurora](docs/images/themes/aurora.png) | ![Ember](docs/images/themes/ember.png) | ![Nord](docs/images/themes/nord.png) |
| **Rose** | **Vapor** | **Mono** |
| ![Rose](docs/images/themes/rose.png) | ![Vapor](docs/images/themes/vapor.png) | ![Mono](docs/images/themes/mono.png) |

**Jellyfish**, shown at the top, has jellyfish drifting through the sliders, the settings window and the
voice overlay. They're drawn live, and hold still if you've turned Windows animations off.

## Settings

| General | Voice typing |
|:-:|:-:|
| ![General settings](docs/images/settings-general.png) | ![Voice typing settings](docs/images/settings-voice.png) |
| **Appearance** | **Layout** |
| ![Theme picker](docs/images/settings-themes.png) | ![Layout settings](docs/images/settings-layout.png) |

Aurelia is translated into more than 30 languages. The newest settings are in English only for now.

## Privacy

No analytics, no crash reporting and no telemetry. Aurelia itself makes no network requests. The only
downloads are the ones in the voice typing setup, when you choose to run it. See [Privacy.md](Privacy.md).

## Building

You need the [.NET 9 SDK](https://dotnet.microsoft.com/download/dotnet/9.0). Visual Studio is not
required.

```bash
git clone https://github.com/hasan-ismail/Aurelia.git
cd Aurelia

# run it
dotnet run --project Aurelia/Aurelia.csproj -p:Platform=x64

# or build the portable output the releases use
dotnet publish Aurelia/Aurelia.csproj -c Release -r win-x64 --self-contained true -p:Platform=x64 -o out
```

## Contributing

Bug reports and pull requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). When reporting a
problem, please include your Windows build number (`winver`); it matters more than you'd think for
this app.

## Credits

Aurelia started as a fork of ModernFlyouts, and still contains MIT-licensed code from it; that
code's copyright notices are kept in [NOTICE.md](NOTICE.md), as its licence requires.

Built with [NAudio](https://github.com/naudio/NAudio),
[ModernWpf](https://github.com/Kinnara/ModernWpf) and
[Hardcodet.NotifyIcon.Wpf](https://github.com/hardcodet/wpf-notifyicon).
Third-party licences are listed in [NOTICE.md](NOTICE.md).

## License

Aurelia is free software under the **[GNU Affero General Public License v3.0](LICENSE)**.

You can use it, study it, change it and share it. If you distribute a modified version — or run one
where other people can interact with it over a network — you have to offer them the source of your
version under the same licence.

Parts of Aurelia derive from MIT-licensed projects. MIT allows redistribution under the AGPL as long
as the original notices travel with the code; those notices are in [NOTICE.md](NOTICE.md) and
continue to govern those portions. Every package Aurelia depends on is MIT-licensed.
