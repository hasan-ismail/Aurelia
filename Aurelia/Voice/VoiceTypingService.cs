// Copyright (c) 2026 Hasan Ismail and Aurelia contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Aurelia.Helpers;
using Aurelia.UI;
using ModernWpf;
using System;
using System.Collections;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Threading;

namespace Aurelia.Voice
{
    /// <summary>Lifecycle of the Aurelia Voice sidecar process, as Aurelia sees it.</summary>
    public enum VoiceHostState
    {
        /// <summary>Voice typing is switched off; no process.</summary>
        Off,
        /// <summary>Switched on, but no usable Python venv / sidecar files were found.</summary>
        NotInstalled,
        /// <summary>Process launched, waiting for its "hello".</summary>
        Starting,
        /// <summary>Process running and talking to us.</summary>
        Running,
        /// <summary>Exited unexpectedly; about to be relaunched.</summary>
        Restarting,
        /// <summary>Gave up after repeated crashes (see <see cref="VoiceTypingService.HostError"/>).</summary>
        Failed
    }

    /// <summary>The sidecar's model state machine (SPEC §10.1).</summary>
    public enum VoiceModelState
    {
        Unloaded,
        Loading,
        Ready
    }

    /// <summary>One entry of the Language picker. <see cref="Code"/> "" means auto-detect.</summary>
    public sealed record VoiceLanguage(string Code, string DisplayName)
    {
        public override string ToString() => DisplayName;
    }

    /// <summary>
    /// Aurelia's side of the Aurelia Voice module: owns the Python sidecar
    /// (<c>pythonw -m npu_dictate --managed</c>), mirrors its config and status for the settings
    /// page, and forwards changes to it over the JSON-lines protocol in SPEC §11.3.
    /// </summary>
    /// <remarks>
    /// This file is the public contract the settings UI binds to. Every property raises
    /// PropertyChanged on the UI thread. Config-backed setters send <c>{"cmd":"set"}</c> while the
    /// sidecar runs, and write <c>%APPDATA%\npu-dictate\config.json</c> directly while it is stopped.
    /// User-facing text is not produced here: the UI maps the enums to localized strings.
    /// Error strings (<see cref="HostError"/>, <see cref="ModelError"/>, <see cref="HotkeyError"/>)
    /// are short English sentences shown as-is.
    /// </remarks>
    public sealed partial class VoiceTypingService : ObservableObject
    {
        public static IReadOnlyList<string> Devices { get; } = new[] { "NPU", "GPU", "CPU" };

        public static IReadOnlyList<VoiceLanguage> Languages { get; } = new[]
        {
            new VoiceLanguage("", "Detect automatically"),
            new VoiceLanguage("en", "English"),
            new VoiceLanguage("ar", "Arabic"),
            new VoiceLanguage("zh", "Chinese"),
            new VoiceLanguage("nl", "Dutch"),
            new VoiceLanguage("fr", "French"),
            new VoiceLanguage("de", "German"),
            new VoiceLanguage("hi", "Hindi"),
            new VoiceLanguage("id", "Indonesian"),
            new VoiceLanguage("it", "Italian"),
            new VoiceLanguage("ja", "Japanese"),
            new VoiceLanguage("ko", "Korean"),
            new VoiceLanguage("ms", "Malay"),
            new VoiceLanguage("fa", "Persian"),
            new VoiceLanguage("pl", "Polish"),
            new VoiceLanguage("pt", "Portuguese"),
            new VoiceLanguage("ru", "Russian"),
            new VoiceLanguage("es", "Spanish"),
            new VoiceLanguage("sv", "Swedish"),
            new VoiceLanguage("tr", "Turkish"),
            new VoiceLanguage("uk", "Ukrainian"),
            new VoiceLanguage("ur", "Urdu"),
            new VoiceLanguage("vi", "Vietnamese"),
        };

        /// <summary>Theme choices for the overlay: follow Aurelia (Jellyfish when that preset is on), or pin one.</summary>
        public static IReadOnlyList<string> Themes { get; } = new[] { "auto", "ice", "jellyfish" };

        #region Host internals

        private const string ManagedArguments = "-m npu_dictate --managed";

        /// <summary>Waits before relaunching after the 1st, 2nd and 3rd crash within <see cref="CrashWindow"/>.</summary>
        private static readonly TimeSpan[] RestartDelays =
            { TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(3), TimeSpan.FromSeconds(10) };

        private static readonly TimeSpan CrashWindow = TimeSpan.FromSeconds(60);

        /// <summary>More crashes than this within <see cref="CrashWindow"/> and we give up (SPEC §11.2).</summary>
        private const int MaxCrashesInWindow = 3;

        /// <summary>How long a stop waits for a clean exit before killing the job (SPEC §11.2).</summary>
        private static readonly TimeSpan StopGrace = TimeSpan.FromSeconds(2);

        private static readonly TimeSpan NumberDebounce = TimeSpan.FromMilliseconds(300);
        private static readonly TimeSpan PathDebounce = TimeSpan.FromMilliseconds(500);

        private readonly VoiceHostLog log = VoiceHostLog.Instance;

        /// <summary>Guards <see cref="current"/> transitions and <see cref="shutdownStarted"/>.</summary>
        private readonly object gate = new();

        private readonly List<DateTime> crashTimes = new();
        private readonly Dictionary<string, object> debouncedValues = new(StringComparer.Ordinal);

        private Dispatcher dispatcher;
        private DispatcherTimer restartTimer;
        private DispatcherTimer debounceTimer;
        private DispatcherTimer pythonPathTimer;

        /// <summary>The run we are talking to. Set under <see cref="gate"/>; read anywhere.</summary>
        private volatile SidecarProcess current;
        private volatile bool shutdownStarted;

        /// <summary>Bumped by every start and stop, so a launch that is overtaken drops itself.</summary>
        private int launchGeneration;

        /// <summary>The previous run's stop, which the next launch waits for (hotkey, config file).</summary>
        private Task previousStop = Task.CompletedTask;

        private bool initialized;

        /// <summary>Set while applying values that came from the sidecar or the file, so they aren't echoed back.</summary>
        private bool applyingRemote;

        private bool themePushQueued;
        private string lastPushedTheme;
        private string lastPushedAccent;

        #endregion

        public VoiceTypingService()
        {
            ToggleDictationCommand = new RelayCommand(() => SendCommand("toggle"), () => HostState == VoiceHostState.Running);
            RetryCommand = new RelayCommand(() => SendCommand("retry"), () => HostState == VoiceHostState.Running);
            RunSetupCommand = new RelayCommand(RunSetup);
            OpenLogsCommand = new RelayCommand(OpenLogs);
            RestartCommand = new RelayCommand(Restart);
        }

        #region Raised for the UI

        /// <summary>The sidecar's tray "Settings…" was clicked: open the settings window on the Voice typing page.</summary>
        public event EventHandler OpenSettingsRequested;

        #endregion

        #region Master switch and host state

        private bool isEnabled;
        /// <summary>Persisted in Aurelia's settings. On starts the sidecar; off stops it.</summary>
        public bool IsEnabled
        {
            get => isEnabled;
            set
            {
                if (SetProperty(ref isEnabled, value))
                {
                    OnIsEnabledChanged();
                }
            }
        }

        private VoiceHostState hostState = VoiceHostState.Off;
        public VoiceHostState HostState
        {
            get => hostState;
            private set
            {
                if (SetProperty(ref hostState, value))
                {
                    ToggleDictationCommand.NotifyCanExecuteChanged();
                    RetryCommand.NotifyCanExecuteChanged();
                }
            }
        }

        private string hostError;
        public string HostError { get => hostError; private set => SetProperty(ref hostError, value); }

        #endregion

        #region Live status from the sidecar

        private VoiceModelState modelState = VoiceModelState.Unloaded;
        public VoiceModelState ModelState { get => modelState; private set => SetProperty(ref modelState, value); }

        private bool isDictating;
        public bool IsDictating { get => isDictating; private set => SetProperty(ref isDictating, value); }

        private string modelName = "whisper-base-int8";
        /// <summary>Folder name of the loaded / selected model, e.g. "whisper-base-int8".</summary>
        public string ModelName { get => modelName; private set => SetProperty(ref modelName, value); }

        private string device = "NPU";
        /// <summary>Device the model runs on right now.</summary>
        public string Device { get => device; private set => SetProperty(ref device, value); }

        private double? latencyMs;
        /// <summary>Rolling average inference time per pass, or null before the first pass.</summary>
        public double? LatencyMs { get => latencyMs; private set => SetProperty(ref latencyMs, value); }

        private string modelError;
        /// <summary>Last model load failure, e.g. "NPU load failed — see log"; null when fine.</summary>
        public string ModelError { get => modelError; private set => SetProperty(ref modelError, value); }

        #endregion

        #region Hotkey

        private string hotkey = "ctrl+alt+v";
        /// <summary>Canonical hotkey string, e.g. "ctrl+alt+v". Setting it re-registers in the sidecar.</summary>
        public string Hotkey
        {
            get => hotkey;
            set
            {
                if (string.IsNullOrWhiteSpace(value) && !applyingRemote)
                {
                    return;
                }

                if (SetProperty(ref hotkey, value) && CanPush)
                {
                    if (LiveProcess == null)
                    {
                        // Nothing registers it until the sidecar runs, so there is no result to wait for.
                        HotkeyDisplay = FormatHotkey(value);
                        HotkeyOk = true;
                        HotkeyError = null;
                    }

                    PushConfig("hotkey", value);
                }
            }
        }

        private string hotkeyDisplay = "Ctrl + Alt + V";
        /// <summary>Pretty form of <see cref="Hotkey"/>, e.g. "Ctrl + Alt + V".</summary>
        public string HotkeyDisplay { get => hotkeyDisplay; private set => SetProperty(ref hotkeyDisplay, value); }

        private bool hotkeyOk = true;
        public bool HotkeyOk { get => hotkeyOk; private set => SetProperty(ref hotkeyOk, value); }

        private string hotkeyError;
        public string HotkeyError { get => hotkeyError; private set => SetProperty(ref hotkeyError, value); }

        /// <summary>Unregisters the global hotkey while the settings page records a new one.</summary>
        public void SuspendHotkey() => SendCommand("suspend_hotkey");

        /// <summary>Re-registers the hotkey after recording ends (whether or not it changed).</summary>
        public void ResumeHotkey() => SendCommand("resume_hotkey");

        #endregion

        #region Pickers

        /// <summary>Folder names under <see cref="ModelsRoot"/> that contain openvino_encoder_model.xml.</summary>
        public ObservableCollection<string> AvailableModels { get; } = new();

        /// <summary>Input device names reported by the sidecar. The UI adds its own "System default" entry.</summary>
        public ObservableCollection<string> Microphones { get; } = new();

        #endregion

        #region Config-backed settings (two-way bindable)

        private string selectedModel = "whisper-base-int8";
        /// <summary>Folder name under <see cref="ModelsRoot"/>; maps to config model_dir.</summary>
        public string SelectedModel
        {
            get => selectedModel;
            set
            {
                if (string.IsNullOrEmpty(value) && !applyingRemote)
                {
                    // A ComboBox clears its selection while its list is refilled. That is not a
                    // choice; keep the model and let the control pick it up again.
                    RaiseLater(nameof(SelectedModel));
                    return;
                }

                if (SetProperty(ref selectedModel, value))
                {
                    if (LiveProcess == null)
                    {
                        ModelName = value;
                    }

                    PushConfig("model_dir", Path.Combine(ModelsRoot ?? string.Empty, value ?? string.Empty));
                }
            }
        }

        private string selectedDevice = "NPU";
        public string SelectedDevice
        {
            get => selectedDevice;
            set
            {
                if (string.IsNullOrEmpty(value) && !applyingRemote)
                {
                    RaiseLater(nameof(SelectedDevice));
                    return;
                }

                if (SetProperty(ref selectedDevice, value))
                {
                    if (LiveProcess == null)
                    {
                        Device = value;
                    }

                    PushConfig("device", value);
                }
            }
        }

        private string selectedMicrophone;
        /// <summary>null or "" = system default.</summary>
        public string SelectedMicrophone
        {
            get => selectedMicrophone;
            set
            {
                if (SetProperty(ref selectedMicrophone, value))
                {
                    PushConfig("mic_device", string.IsNullOrEmpty(value) ? null : value);
                }
            }
        }

        private string language = "en";
        /// <summary>"" = detect automatically.</summary>
        public string Language
        {
            get => language;
            set
            {
                if (value == null && !applyingRemote)
                {
                    // "" is the auto-detect entry; null only comes from a ComboBox being refilled.
                    RaiseLater(nameof(Language));
                    return;
                }

                if (SetProperty(ref language, value ?? string.Empty))
                {
                    PushConfig("language", string.IsNullOrEmpty(language) ? null : language);
                }
            }
        }

        private int silenceMs = 700;
        public int SilenceMs
        {
            get => silenceMs;
            set
            {
                if (SetProperty(ref silenceMs, value))
                {
                    PushConfig("silence_ms", value, NumberDebounce);
                }
            }
        }

        private int partialIntervalMs = 400;
        public int PartialIntervalMs
        {
            get => partialIntervalMs;
            set
            {
                if (SetProperty(ref partialIntervalMs, value))
                {
                    PushConfig("partial_interval_ms", value, NumberDebounce);
                }
            }
        }

        private int typeDelayMs = 8;
        public int TypeDelayMs
        {
            get => typeDelayMs;
            set
            {
                if (SetProperty(ref typeDelayMs, value))
                {
                    PushConfig("type_delay_ms", value, NumberDebounce);
                }
            }
        }

        private bool leadingSpace = true;
        public bool LeadingSpace
        {
            get => leadingSpace;
            set
            {
                if (SetProperty(ref leadingSpace, value))
                {
                    PushConfig("leading_space", value);
                }
            }
        }

        private bool fixMidSentenceCaps = true;
        public bool FixMidSentenceCaps
        {
            get => fixMidSentenceCaps;
            set
            {
                if (SetProperty(ref fixMidSentenceCaps, value))
                {
                    PushConfig("fix_mid_sentence_caps", value);
                }
            }
        }

        private bool showSplashOnLaunch = true;
        public bool ShowSplashOnLaunch
        {
            get => showSplashOnLaunch;
            set
            {
                if (SetProperty(ref showSplashOnLaunch, value))
                {
                    PushConfig("show_splash_on_launch", value);
                }
            }
        }

        private int idleUnloadMinutes = 15;
        /// <summary>0 = never unload.</summary>
        public int IdleUnloadMinutes
        {
            get => idleUnloadMinutes;
            set
            {
                if (SetProperty(ref idleUnloadMinutes, value))
                {
                    PushConfig("idle_unload_minutes", value, NumberDebounce);
                }
            }
        }

        private bool debugSaveAudio;
        public bool DebugSaveAudio
        {
            get => debugSaveAudio;
            set
            {
                if (SetProperty(ref debugSaveAudio, value))
                {
                    PushConfig("debug_save_audio", value);
                }
            }
        }

        private string voiceTheme = "auto";
        /// <summary>"auto" | "ice" | "jellyfish" (see <see cref="Themes"/>).</summary>
        public string VoiceTheme
        {
            get => voiceTheme;
            set
            {
                if (string.IsNullOrEmpty(value) && !applyingRemote)
                {
                    RaiseLater(nameof(VoiceTheme));
                    return;
                }

                if (SetProperty(ref voiceTheme, value))
                {
                    PushConfig("theme", value);
                }
            }
        }

        private string pythonPath = DefaultValuesStore.VoicePythonPath;
        /// <summary>The venv folder. Persisted in Aurelia's settings, not in config.json.</summary>
        public string PythonPath
        {
            get => pythonPath;
            set
            {
                if (SetProperty(ref pythonPath, value ?? string.Empty) && CanPush)
                {
                    AppDataHelper.VoicePythonPath = pythonPath;

                    // Typed paths arrive a keystroke at a time; relaunch once typing settles.
                    pythonPathTimer.Stop();
                    pythonPathTimer.Start();
                }
            }
        }

        private string modelsRoot = @"C:\npu";
        /// <summary>config models_root.</summary>
        public string ModelsRoot
        {
            get => modelsRoot;
            set
            {
                if (string.IsNullOrWhiteSpace(value) && !applyingRemote)
                {
                    RaiseLater(nameof(ModelsRoot));
                    return;
                }

                if (SetProperty(ref modelsRoot, value))
                {
                    PushConfig("models_root", value, PathDebounce);
                }
            }
        }

        #endregion

        #region Commands

        /// <summary>Same as pressing the hotkey.</summary>
        public IRelayCommand ToggleDictationCommand { get; }

        /// <summary>Retry a failed model load.</summary>
        public IRelayCommand RetryCommand { get; }

        /// <summary>Runs npu-dictate\tools\setup.ps1 in a visible PowerShell window.</summary>
        public IRelayCommand RunSetupCommand { get; }

        /// <summary>Opens %APPDATA%\npu-dictate\logs in Explorer.</summary>
        public IRelayCommand OpenLogsCommand { get; }

        /// <summary>Stops and relaunches the sidecar (also clears <see cref="VoiceHostState.Failed"/>).</summary>
        public IRelayCommand RestartCommand { get; }

        #endregion

        #region Lifecycle (called by FlyoutHandler)

        /// <summary>Called once on the UI thread after FlyoutHandler has initialized.</summary>
        public void Initialize()
        {
            if (initialized)
            {
                return;
            }

            dispatcher = Dispatcher.CurrentDispatcher;

            restartTimer = new DispatcherTimer(DispatcherPriority.Normal, dispatcher);
            restartTimer.Tick += (_, _) => OnRestartTimerTick();

            debounceTimer = new DispatcherTimer(DispatcherPriority.Normal, dispatcher) { Interval = NumberDebounce };
            debounceTimer.Tick += (_, _) => FlushDebounced();

            pythonPathTimer = new DispatcherTimer(DispatcherPriority.Normal, dispatcher) { Interval = PathDebounce };
            pythonPathTimer.Tick += (_, _) => OnPythonPathSettled();

            log.Info($"Aurelia {Program.AppVersion} ({Program.AppName}) voice host starting; config {VoiceConfigFile.FilePath}.");

            pythonPath = AppDataHelper.VoicePythonPath;
            OnPropertyChanged(nameof(PythonPath));

            MirrorConfigFile();

            if (FlyoutHandler.Instance?.UIManager is UIManager uiManager)
            {
                uiManager.PropertyChanged += OnUIManagerPropertyChanged;
            }

            ThemeManager.Current.ActualAccentColorChanged += (_, _) => QueueThemePush();

            // Catches exits that bypass SafelyExitApplication. A no-op once Shutdown has run.
            AppDomain.CurrentDomain.ProcessExit += (_, _) => Shutdown();

            initialized = true;

            isEnabled = AppDataHelper.VoiceTypingEnabled;
            OnPropertyChanged(nameof(IsEnabled));

            if (isEnabled)
            {
                StartSidecar();
            }
            else
            {
                RescanModelsLocally();
            }
        }

        /// <summary>
        /// Stops the sidecar. Safe from any thread, safe to call twice, and never blocks for more
        /// than about 2 seconds, so it can't delay a Windows restart or shutdown.
        /// </summary>
        public void Shutdown()
        {
            if (dispatcher != null && dispatcher.CheckAccess())
            {
                // A slider moved in the last 300 ms still reaches the sidecar (or the file).
                FlushDebounced();
            }

            SidecarProcess process;

            lock (gate)
            {
                if (shutdownStarted)
                {
                    return;
                }

                shutdownStarted = true;
                process = current;
                current = null;
            }

            Interlocked.Increment(ref launchGeneration);

            try
            {
                if (process != null)
                {
                    log.Info($"Aurelia is exiting: stopping sidecar #{process.Number} (pid {process.ProcessId}).");
                    process.Stop(StopGrace);
                }

                VoiceConfigFile.WaitIdle(TimeSpan.FromMilliseconds(200));
            }
            catch (Exception ex)
            {
                log.Error($"Shutdown failed: {ex}");
            }

            log.Flush(TimeSpan.FromMilliseconds(200));
        }

        /// <summary>
        /// The WM_QUERYENDSESSION variant of <see cref="Shutdown"/>: asks the sidecar to quit and
        /// closes its stdin, without waiting. If Windows ends Aurelia first, the job kills it.
        /// </summary>
        internal void ShutdownFast()
        {
            SidecarProcess process;

            lock (gate)
            {
                if (shutdownStarted)
                {
                    return;
                }

                shutdownStarted = true;
                process = current;
                current = null;
            }

            Interlocked.Increment(ref launchGeneration);
            process?.RequestStop();
            log.Info("Windows is ending the session: asked the sidecar to quit.");
        }

        #endregion

        #region Starting and stopping

        /// <summary>The run to send commands to: launched, not asked to quit. Null otherwise.</summary>
        private SidecarProcess LiveProcess => current is { StopRequested: false } process ? process : null;

        /// <summary>True when a setter's change came from the UI and should go out.</summary>
        private bool CanPush => initialized && !applyingRemote;

        private void OnIsEnabledChanged()
        {
            if (!initialized)
            {
                return;
            }

            AppDataHelper.VoiceTypingEnabled = isEnabled;

            if (isEnabled)
            {
                crashTimes.Clear();
                StartSidecar();
            }
            else
            {
                StopSidecar("voice typing was switched off");
            }
        }

        private void StartSidecar()
        {
            if (!initialized || !isEnabled || shutdownStarted || current != null)
            {
                return;
            }

            restartTimer.Stop();

            // Pending slider values belong in the file the new run reads at startup.
            FlushDebounced();

            string venv = pythonPath ?? string.Empty;
            string executable = string.IsNullOrWhiteSpace(venv) ? null : Path.Combine(venv, "Scripts", "pythonw.exe");
            string directory = ResolveSidecarDirectory();

            if (executable == null || !File.Exists(executable))
            {
                SetNotInstalled($"No Python environment was found at {(string.IsNullOrWhiteSpace(venv) ? "(empty path)" : venv)} (Scripts\\pythonw.exe is missing).");
                return;
            }

            if (directory == null)
            {
                SetNotInstalled("The Aurelia Voice files (the npu_dictate folder) were not found next to Aurelia.");
                return;
            }

            HostError = null;
            HostState = VoiceHostState.Starting;

            var environment = BuildEnvironment(directory);
            int generation = Interlocked.Increment(ref launchGeneration);
            Task prior = previousStop;

            Task.Run(() =>
            {
                // Let the previous run let go of the hotkey and finish writing config.json.
                try
                {
                    prior.Wait(TimeSpan.FromSeconds(3));
                }
                catch
                {
                    // Its failure is not ours.
                }

                VoiceConfigFile.WaitIdle(TimeSpan.FromSeconds(2));

                SidecarProcess started = null;
                Exception failure = null;

                lock (gate)
                {
                    if (shutdownStarted || generation != Volatile.Read(ref launchGeneration))
                    {
                        return;
                    }

                    var process = new SidecarProcess(executable, ManagedArguments, directory, environment);
                    process.LineReceived += OnSidecarLine;
                    process.Exited += OnSidecarExited;

                    try
                    {
                        process.Start();
                        current = process;
                        started = process;
                    }
                    catch (Exception ex)
                    {
                        failure = ex;
                    }
                }

                if (started != null)
                {
                    log.Info($"Started sidecar #{started.Number}: pid {started.ProcessId}, \"{executable}\" {ManagedArguments}, in {directory}.");
                }

                Post(() => OnLaunchCompleted(generation, failure));
            });
        }

        private void OnLaunchCompleted(int generation, Exception failure)
        {
            if (failure == null || generation != launchGeneration)
            {
                return;
            }

            log.Error($"Could not start the sidecar: {failure}");
            HostState = VoiceHostState.Failed;
            HostError = $"Python could not be started ({failure.Message}).";
        }

        /// <summary>Stops the current run (if any) without restarting it, and goes to Off.</summary>
        private void StopSidecar(string reason)
        {
            // Values still being debounced go out first, so the sidecar saves them before it quits.
            FlushDebounced();

            Interlocked.Increment(ref launchGeneration);
            restartTimer?.Stop();

            SidecarProcess process;

            lock (gate)
            {
                process = current;
                current = null;
            }

            if (process != null)
            {
                log.Info($"Stopping sidecar #{process.Number} (pid {process.ProcessId}): {reason}.");
                process.RequestStop();
                previousStop = Task.Run(() => process.Stop(StopGrace));
            }

            ResetLiveStatus();
            HostError = null;
            HostState = VoiceHostState.Off;
            RescanModelsLocally();
        }

        private void Restart()
        {
            if (!initialized)
            {
                return;
            }

            log.Info("Restart requested.");
            crashTimes.Clear();
            StopSidecar("restart requested");

            if (isEnabled)
            {
                StartSidecar();
            }
        }

        private void OnPythonPathSettled()
        {
            pythonPathTimer.Stop();

            if (isEnabled && !shutdownStarted)
            {
                log.Info($"Python environment changed to {pythonPath}.");
                Restart();
            }
        }

        private void OnRestartTimerTick()
        {
            restartTimer.Stop();

            if (hostState == VoiceHostState.Restarting && isEnabled && !shutdownStarted)
            {
                StartSidecar();
            }
        }

        private void SetNotInstalled(string error)
        {
            log.Warn($"Not installed: {error}");
            ResetLiveStatus();
            HostError = error;
            HostState = VoiceHostState.NotInstalled;
            RescanModelsLocally();
        }

        private void OnSidecarExited(SidecarProcess process, int exitCode)
        {
            Post(() => HandleExit(process, exitCode));
        }

        private void HandleExit(SidecarProcess process, int exitCode)
        {
            bool wasCurrent;

            lock (gate)
            {
                wasCurrent = ReferenceEquals(current, process);

                if (wasCurrent)
                {
                    current = null;
                }
            }

            string lastError = process.LastErrorLine;

            if (!wasCurrent || process.StopRequested || shutdownStarted)
            {
                log.Info($"Sidecar #{process.Number} (pid {process.ProcessId}) exited with code {exitCode}.");
                return;
            }

            log.Warn($"Sidecar #{process.Number} (pid {process.ProcessId}) exited unexpectedly with code {exitCode}." +
                     (lastError != null ? $" Last stderr line: {lastError}" : string.Empty));

            ResetLiveStatus();

            if (!isEnabled)
            {
                HostState = VoiceHostState.Off;
                return;
            }

            var now = DateTime.UtcNow;
            crashTimes.RemoveAll(t => now - t > CrashWindow);
            crashTimes.Add(now);

            if (crashTimes.Count > MaxCrashesInWindow)
            {
                HostError = $"Aurelia Voice crashed {crashTimes.Count} times in a minute, so it was stopped." +
                            (lastError != null ? " " + lastError : string.Empty);
                HostState = VoiceHostState.Failed;
                log.Error($"Giving up after {crashTimes.Count} crashes within {CrashWindow.TotalSeconds:0} s. Use Restart to try again.");
                RescanModelsLocally();
                return;
            }

            var delay = RestartDelays[crashTimes.Count - 1];
            log.Info($"Restarting in {delay.TotalSeconds:0} s (crash {crashTimes.Count} within {CrashWindow.TotalSeconds:0} s).");
            HostState = VoiceHostState.Restarting;
            restartTimer.Interval = delay;
            restartTimer.Start();
        }

        /// <summary>Clears what only a running sidecar can know.</summary>
        private void ResetLiveStatus()
        {
            ModelState = VoiceModelState.Unloaded;
            IsDictating = false;
            LatencyMs = null;
            ModelError = null;
            ModelName = selectedModel;
            Device = selectedDevice;
            HotkeyDisplay = FormatHotkey(hotkey);
            HotkeyOk = true;
            HotkeyError = null;
        }

        /// <summary>
        /// Where the npu_dictate package lives: %AURELIA_VOICE_DIR% (development and tests), then
        /// voice\ next to AureliaFlyouts.exe (installed), then an npu-dictate\ folder above the exe
        /// (a build running from bin\). Null when none has npu_dictate\__main__.py.
        /// </summary>
        internal string ResolveSidecarDirectory()
        {
            static bool HasPackage(string folder) =>
                !string.IsNullOrWhiteSpace(folder) && File.Exists(Path.Combine(folder, "npu_dictate", "__main__.py"));

            string fromEnvironment = Environment.GetEnvironmentVariable("AURELIA_VOICE_DIR");

            if (!string.IsNullOrWhiteSpace(fromEnvironment))
            {
                if (HasPackage(fromEnvironment))
                {
                    return Path.GetFullPath(fromEnvironment);
                }

                log.Warn($"AURELIA_VOICE_DIR ({fromEnvironment}) has no npu_dictate\\__main__.py; ignoring it.");
            }

            string baseDirectory = AppContext.BaseDirectory;
            string bundled = Path.Combine(baseDirectory, "voice");

            if (HasPackage(bundled))
            {
                return bundled;
            }

            for (var folder = new DirectoryInfo(baseDirectory); folder != null; folder = folder.Parent)
            {
                string candidate = Path.Combine(folder.FullName, "npu-dictate");

                if (HasPackage(candidate))
                {
                    return candidate;
                }
            }

            return null;
        }

        private static Dictionary<string, string> BuildEnvironment(string sidecarDirectory)
        {
            var environment = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

            foreach (DictionaryEntry entry in Environment.GetEnvironmentVariables())
            {
                if (entry.Key is string key && entry.Value is string value)
                {
                    environment[key] = value;
                }
            }

            // A global PYTHONHOME breaks venvs; the venv decides which interpreter runs.
            environment.Remove("PYTHONHOME");

            environment["PYTHONPATH"] = sidecarDirectory;
            environment["PYTHONUTF8"] = "1";
            environment["PYTHONIOENCODING"] = "utf-8";
            environment["PYTHONUNBUFFERED"] = "1";

            return environment;
        }

        #endregion

        #region Protocol: events from the sidecar

        private void OnSidecarLine(SidecarProcess process, string line)
        {
            JsonObject message;

            try
            {
                message = JsonNode.Parse(line) as JsonObject;
            }
            catch (JsonException ex)
            {
                log.Warn($"#{process.Number} sent a malformed line ({ex.Message}): {Truncate(line, 500)}");
                return;
            }

            if (message == null || !TryGetString(message, "event", out string name) || name == null)
            {
                log.Warn($"#{process.Number} sent a line that is not an event: {Truncate(line, 500)}");
                return;
            }

            log.Debug($"<- #{process.Number} {Truncate(line, 4000)}");
            Post(() => HandleEvent(process, name, message));
        }

        private void HandleEvent(SidecarProcess process, string name, JsonObject message)
        {
            if (!ReferenceEquals(process, current))
            {
                return;
            }

            try
            {
                switch (name)
                {
                    case "hello":
                        OnHello(process, message);
                        break;

                    case "config":
                        if (message["config"] is JsonObject config)
                        {
                            ApplyConfig(config);
                        }
                        break;

                    case "devices":
                        ApplyDevices(message);
                        break;

                    case "status":
                        ApplyStatus(message);
                        break;

                    case "hotkey":
                        ApplyHotkey(message);
                        break;

                    case "open_settings":
                        OpenSettingsRequested?.Invoke(this, EventArgs.Empty);
                        break;

                    case "quit_requested":
                        log.Info($"Sidecar #{process.Number} asked to quit (its tray Quit): switching voice typing off.");
                        IsEnabled = false;
                        break;

                    default:
                        log.Debug($"Ignored unknown event \"{name}\".");
                        break;
                }
            }
            catch (Exception ex)
            {
                // One bad field must not take Aurelia down.
                log.Error($"Handling the \"{name}\" event failed: {ex}");
            }
        }

        private void OnHello(SidecarProcess process, JsonObject message)
        {
            TryGetString(message, "version", out string version);
            TryGetInt(message, "pid", out int pid);

            log.Info($"Sidecar #{process.Number} is running: version {version ?? "?"}, interpreter pid {pid}, " +
                     $"job processes [{string.Join(", ", process.GetJobProcessIds())}].");

            if (message["config"] is JsonObject config)
            {
                ApplyConfig(config);
            }

            ApplyDevices(message);

            HostError = null;
            HostState = VoiceHostState.Running;

            lastPushedTheme = null;
            lastPushedAccent = null;
            PushTheme();
        }

        private void ApplyConfig(JsonObject config)
        {
            applyingRemote = true;

            try
            {
                bool live = LiveProcess != null;

                if (TryGetString(config, "hotkey", out string hotkeyValue) && !string.IsNullOrWhiteSpace(hotkeyValue))
                {
                    Hotkey = hotkeyValue;

                    if (!live)
                    {
                        HotkeyDisplay = FormatHotkey(hotkeyValue);
                    }
                }

                if (TryGetString(config, "models_root", out string root) && !string.IsNullOrWhiteSpace(root) &&
                    !debouncedValues.ContainsKey("models_root"))
                {
                    ModelsRoot = root;
                }

                if (TryGetString(config, "model_dir", out string modelDir) && !string.IsNullOrWhiteSpace(modelDir))
                {
                    string folder = Path.GetFileName(modelDir.TrimEnd('\\', '/'));

                    if (!string.IsNullOrEmpty(folder))
                    {
                        SelectedModel = folder;

                        if (!live)
                        {
                            ModelName = folder;
                        }
                    }
                }

                if (TryGetString(config, "device", out string deviceValue) && !string.IsNullOrWhiteSpace(deviceValue))
                {
                    SelectedDevice = deviceValue;

                    if (!live)
                    {
                        Device = deviceValue;
                    }
                }

                if (TryGetString(config, "language", out string languageValue))
                {
                    Language = languageValue ?? string.Empty;
                }

                if (TryGetString(config, "mic_device", out string mic))
                {
                    SelectedMicrophone = string.IsNullOrEmpty(mic) ? null : mic;
                }

                if (TryGetInt(config, "silence_ms", out int silence) && !debouncedValues.ContainsKey("silence_ms"))
                {
                    SilenceMs = silence;
                }

                if (TryGetInt(config, "partial_interval_ms", out int partial) && !debouncedValues.ContainsKey("partial_interval_ms"))
                {
                    PartialIntervalMs = partial;
                }

                if (TryGetInt(config, "type_delay_ms", out int typeDelay) && !debouncedValues.ContainsKey("type_delay_ms"))
                {
                    TypeDelayMs = typeDelay;
                }

                if (TryGetInt(config, "idle_unload_minutes", out int idle) && !debouncedValues.ContainsKey("idle_unload_minutes"))
                {
                    IdleUnloadMinutes = idle;
                }

                if (TryGetBool(config, "leading_space", out bool leading))
                {
                    LeadingSpace = leading;
                }

                if (TryGetBool(config, "fix_mid_sentence_caps", out bool fixCaps))
                {
                    FixMidSentenceCaps = fixCaps;
                }

                if (TryGetBool(config, "show_splash_on_launch", out bool splash))
                {
                    ShowSplashOnLaunch = splash;
                }

                if (TryGetBool(config, "debug_save_audio", out bool saveAudio))
                {
                    DebugSaveAudio = saveAudio;
                }

                if (TryGetString(config, "theme", out string theme) && !string.IsNullOrWhiteSpace(theme))
                {
                    VoiceTheme = theme;
                }
            }
            finally
            {
                applyingRemote = false;
            }
        }

        private void ApplyDevices(JsonObject message)
        {
            if (TryGetStringList(message, "models", out var models))
            {
                SyncCollection(AvailableModels, models, nameof(AvailableModels));
            }

            if (TryGetStringList(message, "microphones", out var microphones))
            {
                SyncCollection(Microphones, microphones, nameof(Microphones));
            }
        }

        private void ApplyStatus(JsonObject message)
        {
            if (TryGetString(message, "model", out string model) && model != null &&
                Enum.TryParse(model, ignoreCase: true, out VoiceModelState state))
            {
                ModelState = state;
            }

            if (TryGetBool(message, "dictating", out bool dictating))
            {
                IsDictating = dictating;
            }

            if (TryGetString(message, "device", out string deviceValue) && !string.IsNullOrEmpty(deviceValue))
            {
                Device = deviceValue;
            }

            if (TryGetString(message, "model_name", out string name) && !string.IsNullOrEmpty(name))
            {
                ModelName = name;
            }

            if (TryGetNullableDouble(message, "latency_ms", out double? latency))
            {
                LatencyMs = latency;
            }

            if (TryGetString(message, "error", out string error))
            {
                ModelError = string.IsNullOrWhiteSpace(error) ? null : error;
            }
        }

        private void ApplyHotkey(JsonObject message)
        {
            applyingRemote = true;

            try
            {
                if (TryGetString(message, "hotkey", out string hotkeyValue) && !string.IsNullOrWhiteSpace(hotkeyValue))
                {
                    Hotkey = hotkeyValue;
                }
            }
            finally
            {
                applyingRemote = false;
            }

            if (TryGetString(message, "display", out string display) && !string.IsNullOrWhiteSpace(display))
            {
                HotkeyDisplay = display;
            }
            else
            {
                HotkeyDisplay = FormatHotkey(hotkey);
            }

            if (TryGetBool(message, "ok", out bool ok))
            {
                HotkeyOk = ok;
            }

            if (TryGetString(message, "error", out string error))
            {
                HotkeyError = string.IsNullOrWhiteSpace(error) ? null : error;
            }
            else if (hotkeyOk)
            {
                HotkeyError = null;
            }
        }

        #endregion

        #region Protocol: commands to the sidecar, config file while stopped

        private void SendCommand(string command)
        {
            var process = LiveProcess;

            if (process == null)
            {
                return;
            }

            string json = "{\"cmd\":\"" + command + "\"}";
            log.Debug($"-> #{process.Number} {json}");
            process.Send(json);
        }

        private void PushConfig(string key, object value, TimeSpan? debounce = null)
        {
            if (!CanPush)
            {
                return;
            }

            if (debounce is TimeSpan delay)
            {
                debouncedValues[key] = value;

                // One timer for everything pending; the longest wait asked for wins.
                if (!debounceTimer.IsEnabled || debounceTimer.Interval < delay)
                {
                    debounceTimer.Interval = delay;
                }

                debounceTimer.Stop();
                debounceTimer.Start();
                return;
            }

            PushConfig(new Dictionary<string, object>(StringComparer.Ordinal) { [key] = value });
        }

        /// <summary>
        /// Sends <c>{"cmd":"set"}</c> while a run is live; otherwise queues a write to config.json
        /// (the sidecar is its only writer while it runs, SPEC §5.9).
        /// </summary>
        private void PushConfig(Dictionary<string, object> values)
        {
            var process = LiveProcess;

            if (process != null)
            {
                string json = JsonSerializer.Serialize(
                    new Dictionary<string, object> { ["cmd"] = "set", ["values"] = values },
                    VoiceConfigFile.JsonOptions);

                log.Debug($"-> #{process.Number} {json}");
                process.Send(json);
            }
            else
            {
                log.Debug($"Sidecar not running; writing {JsonSerializer.Serialize(values, VoiceConfigFile.JsonOptions)} to config.json.");
                VoiceConfigFile.EnqueueUpdate(values);
            }
        }

        private void FlushDebounced()
        {
            debounceTimer?.Stop();

            if (debouncedValues.Count == 0)
            {
                return;
            }

            var values = new Dictionary<string, object>(debouncedValues, StringComparer.Ordinal);
            debouncedValues.Clear();
            debounceTimer.Interval = NumberDebounce;

            PushConfig(values);

            if (values.ContainsKey("models_root"))
            {
                if (LiveProcess != null)
                {
                    SendCommand("refresh_devices");
                }
                else
                {
                    RescanModelsLocally();
                }
            }
        }

        /// <summary>Loads config.json into the properties (startup, while nothing runs yet).</summary>
        private void MirrorConfigFile()
        {
            var config = VoiceConfigFile.TryRead();

            if (config != null)
            {
                ApplyConfig(config);
                log.Debug($"Mirrored {VoiceConfigFile.FilePath}.");
            }

            ResetLiveStatus();
        }

        /// <summary>While the sidecar isn't running, lists the model folders ourselves.</summary>
        private void RescanModelsLocally()
        {
            string root = modelsRoot;

            Task.Run(() =>
            {
                var found = new List<string>();

                try
                {
                    if (Directory.Exists(root))
                    {
                        foreach (string folder in Directory.EnumerateDirectories(root))
                        {
                            if (File.Exists(Path.Combine(folder, "openvino_encoder_model.xml")))
                            {
                                found.Add(Path.GetFileName(folder));
                            }
                        }
                    }
                }
                catch (Exception ex)
                {
                    log.Warn($"Could not list models in {root}: {ex.Message}");
                }

                found.Sort(StringComparer.OrdinalIgnoreCase);

                Post(() =>
                {
                    if (LiveProcess == null && string.Equals(root, modelsRoot, StringComparison.OrdinalIgnoreCase))
                    {
                        SyncCollection(AvailableModels, found, nameof(AvailableModels));
                    }
                });
            });
        }

        #endregion

        #region Theme push (SPEC §11.4)

        private void OnUIManagerPropertyChanged(object sender, PropertyChangedEventArgs e)
        {
            switch (e.PropertyName)
            {
                case nameof(UIManager.FlyoutJellyfishEnabled):
                case nameof(UIManager.FlyoutAccentColor):
                case nameof(UIManager.UseSystemAccentColor):
                    QueueThemePush();
                    break;
            }
        }

        /// <summary>
        /// Coalesces theme changes and reads them once the setter that raised them has finished
        /// (UIManager raises PropertyChanged before it applies the new accent).
        /// </summary>
        private void QueueThemePush()
        {
            if (themePushQueued || dispatcher == null)
            {
                return;
            }

            themePushQueued = true;
            dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(() =>
            {
                themePushQueued = false;
                PushTheme();
            }));
        }

        private void PushTheme()
        {
            var process = LiveProcess;

            if (process == null || hostState != VoiceHostState.Running ||
                FlyoutHandler.Instance?.UIManager is not UIManager uiManager)
            {
                return;
            }

            string theme = uiManager.FlyoutJellyfishEnabled ? "jellyfish" : "default";
            var color = ThemeManager.Current.ActualAccentColor;
            string accent = $"#{color.R:X2}{color.G:X2}{color.B:X2}";

            if (theme == lastPushedTheme && accent == lastPushedAccent)
            {
                return;
            }

            lastPushedTheme = theme;
            lastPushedAccent = accent;

            string json = JsonSerializer.Serialize(
                new Dictionary<string, object>
                {
                    ["cmd"] = "set",
                    ["values"] = new Dictionary<string, object> { ["aurelia_theme"] = theme, ["aurelia_accent"] = accent }
                },
                VoiceConfigFile.JsonOptions);

            log.Debug($"-> #{process.Number} {json}");
            process.Send(json);
        }

        #endregion

        #region Setup and logs

        private void RunSetup()
        {
            try
            {
                string directory = ResolveSidecarDirectory();
                string script = directory == null ? null : Path.Combine(directory, "tools", "setup.ps1");

                if (script == null || !File.Exists(script))
                {
                    log.Error("Run setup: tools\\setup.ps1 was not found.");
                    HostError = "The setup script (tools\\setup.ps1) was not found.";
                    return;
                }

                var startInfo = new ProcessStartInfo("powershell.exe")
                {
                    UseShellExecute = true,
                    WorkingDirectory = directory
                };

                startInfo.ArgumentList.Add("-NoExit");
                startInfo.ArgumentList.Add("-ExecutionPolicy");
                startInfo.ArgumentList.Add("Bypass");
                startInfo.ArgumentList.Add("-File");
                startInfo.ArgumentList.Add(script);

                // setup.ps1 puts the venv at <Root>\npu-env; point it at the chosen venv's parent.
                string venv = (pythonPath ?? string.Empty).TrimEnd('\\', '/');
                if (string.Equals(Path.GetFileName(venv), "npu-env", StringComparison.OrdinalIgnoreCase) &&
                    Path.GetDirectoryName(venv) is string root && root.Length > 0)
                {
                    startInfo.ArgumentList.Add("-Root");
                    startInfo.ArgumentList.Add(root);
                }

                var setup = Process.Start(startInfo);
                log.Info($"Started setup: {script} {string.Join(' ', startInfo.ArgumentList.Skip(5))} (pid {setup?.Id}).");

                if (setup != null)
                {
                    setup.EnableRaisingEvents = true;
                    setup.Exited += (_, _) => Post(() =>
                    {
                        setup.Dispose();

                        // Setup window closed: if we were waiting for an install, try again.
                        if (isEnabled && hostState is VoiceHostState.NotInstalled or VoiceHostState.Failed)
                        {
                            Restart();
                        }
                    });
                }
            }
            catch (Exception ex)
            {
                log.Error($"Run setup failed: {ex}");
            }
        }

        private void OpenLogs()
        {
            try
            {
                string folder = VoiceConfigFile.LogsDirectory;
                Directory.CreateDirectory(folder);
                Process.Start(new ProcessStartInfo(folder) { UseShellExecute = true })?.Dispose();
            }
            catch (Exception ex)
            {
                log.Error($"Open logs failed: {ex}");
            }
        }

        #endregion

        #region Helpers

        protected override void OnPropertyChanged(PropertyChangedEventArgs e)
        {
            base.OnPropertyChanged(e);

            if (initialized && log.DebugEnabled && e.PropertyName != null)
            {
                object value = GetType().GetProperty(e.PropertyName)?.GetValue(this);
                log.Debug($"{e.PropertyName} = {Describe(value)}{(applyingRemote ? " (from sidecar/config)" : string.Empty)}");
            }
        }

        private void Post(Action action)
        {
            var target = dispatcher;

            if (target == null || target.HasShutdownStarted)
            {
                return;
            }

            target.BeginInvoke(DispatcherPriority.Normal, new Action(() =>
            {
                try
                {
                    action();
                }
                catch (Exception ex)
                {
                    log.Error($"Voice host callback failed: {ex}");
                }
            }));
        }

        /// <summary>Re-raises PropertyChanged after the binding that rejected a value has finished.</summary>
        private void RaiseLater(string propertyName)
        {
            dispatcher?.BeginInvoke(DispatcherPriority.DataBind, new Action(() => OnPropertyChanged(propertyName)));
        }

        /// <summary>Makes <paramref name="target"/> equal <paramref name="source"/> with minimal edits,
        /// so a ComboBox bound to it keeps its selection when the item is still there.</summary>
        private void SyncCollection(ObservableCollection<string> target, IList<string> source, string name)
        {
            var wanted = source.Where(s => s != null).Distinct(StringComparer.Ordinal).ToList();

            for (int i = target.Count - 1; i >= 0; i--)
            {
                if (!wanted.Contains(target[i], StringComparer.Ordinal))
                {
                    target.RemoveAt(i);
                }
            }

            for (int i = 0; i < wanted.Count; i++)
            {
                int index = target.IndexOf(wanted[i]);

                if (index == i)
                {
                    continue;
                }

                if (index < 0)
                {
                    target.Insert(i, wanted[i]);
                }
                else
                {
                    target.Move(index, i);
                }
            }

            while (target.Count > wanted.Count)
            {
                target.RemoveAt(target.Count - 1);
            }

            log.Debug($"{name} = [{string.Join(", ", target)}]");
        }

        /// <summary>"ctrl+alt+v" → "Ctrl + Alt + V".</summary>
        internal static string FormatHotkey(string value)
        {
            if (string.IsNullOrWhiteSpace(value))
            {
                return string.Empty;
            }

            var parts = value
                .Split('+', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
                .Select(p => p.Length == 1
                    ? p.ToUpperInvariant()
                    : char.ToUpperInvariant(p[0]) + p.Substring(1).ToLowerInvariant());

            return string.Join(" + ", parts);
        }

        private static bool TryGetString(JsonObject obj, string key, out string value)
        {
            value = null;

            if (!obj.TryGetPropertyValue(key, out JsonNode node))
            {
                return false;
            }

            if (node == null)
            {
                return true;
            }

            return node is JsonValue jsonValue && jsonValue.TryGetValue(out value);
        }

        private static bool TryGetInt(JsonObject obj, string key, out int value)
        {
            value = 0;

            if (!obj.TryGetPropertyValue(key, out JsonNode node) || node is not JsonValue jsonValue)
            {
                return false;
            }

            if (jsonValue.TryGetValue(out int integer))
            {
                value = integer;
                return true;
            }

            if (jsonValue.TryGetValue(out double number) && double.IsFinite(number))
            {
                value = (int)Math.Clamp(Math.Round(number), int.MinValue, int.MaxValue);
                return true;
            }

            return false;
        }

        private static bool TryGetNullableDouble(JsonObject obj, string key, out double? value)
        {
            value = null;

            if (!obj.TryGetPropertyValue(key, out JsonNode node))
            {
                return false;
            }

            if (node == null)
            {
                return true;
            }

            if (node is JsonValue jsonValue && jsonValue.TryGetValue(out double number) && double.IsFinite(number))
            {
                value = number;
                return true;
            }

            return false;
        }

        private static bool TryGetBool(JsonObject obj, string key, out bool value)
        {
            value = false;
            return obj.TryGetPropertyValue(key, out JsonNode node) && node is JsonValue jsonValue &&
                   jsonValue.TryGetValue(out value);
        }

        private static bool TryGetStringList(JsonObject obj, string key, out List<string> values)
        {
            values = null;

            if (!obj.TryGetPropertyValue(key, out JsonNode node) || node is not JsonArray array)
            {
                return false;
            }

            values = new List<string>(array.Count);

            foreach (var item in array)
            {
                if (item is JsonValue jsonValue && jsonValue.TryGetValue(out string text))
                {
                    values.Add(text);
                }
            }

            return true;
        }

        private static string Describe(object value) => value switch
        {
            null => "null",
            string s => "\"" + s + "\"",
            IEnumerable<string> list => "[" + string.Join(", ", list) + "]",
            IRelayCommand => "(command)",
            _ => value.ToString()
        };

        private static string Truncate(string text, int length) =>
            text.Length <= length ? text : text.Substring(0, length) + "…";

        #endregion
    }
}
