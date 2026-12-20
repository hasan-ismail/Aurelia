# Privacy Policy

Aurelia does not collect, store, share or publish any information.

There is no analytics, no crash reporting and no telemetry of any kind. The app makes no network
requests. Your settings are stored locally on your own machine and never leave it.

## Voice typing

Voice typing (Aurelia Voice) turns speech into text entirely on your computer, on its NPU, GPU or
CPU. Audio goes from your microphone to the speech model and nowhere else; it is not sent anywhere
and not saved, unless you switch on *Debug: save audio*, which writes each phrase to
`%APPDATA%\npu-dictate\logs\audio` on your own disk.

The microphone is open only while you are dictating.

Voice typing needs a one-time setup that downloads Python packages (from PyPI) and a speech model
(from Hugging Face). That happens only when you run the setup yourself; Aurelia never downloads
anything on its own.
