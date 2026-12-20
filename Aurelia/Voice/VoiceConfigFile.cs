// Copyright (c) 2026 Hasan Ismail and Aurelia contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;

namespace Aurelia.Voice
{
    /// <summary>
    /// The sidecar's %APPDATA%\npu-dictate\config.json (SPEC §5.9). Aurelia writes it only while the
    /// sidecar is stopped; while it runs, the sidecar is the only writer and Aurelia sends "set".
    /// </summary>
    /// <remarks>
    /// %APPDATA% (and NPU_DICTATE_HOME) are read from the environment first, the way the sidecar's
    /// os.environ reads them, so both processes always agree on the path (the sidecar inherits
    /// Aurelia's environment).
    /// Writes are read-modify-write (unknown keys survive), atomic (temp file, then replace),
    /// queued to one background worker so they never block the UI thread and land in order.
    /// </remarks>
    internal static class VoiceConfigFile
    {
        private static readonly object fileGate = new();
        private static readonly object queueGate = new();
        private static Dictionary<string, object> pendingWrites = new(StringComparer.Ordinal);
        private static bool writerRunning;
        private static readonly ManualResetEventSlim idle = new(true);

        public static readonly JsonSerializerOptions JsonOptions = new()
        {
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
            WriteIndented = false
        };

        private static readonly JsonSerializerOptions fileOptions = new()
        {
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
            WriteIndented = true
        };

        public static string AppDataRoot
        {
            get
            {
                string fromEnv = Environment.GetEnvironmentVariable("APPDATA");

                return !string.IsNullOrWhiteSpace(fromEnv) && Path.IsPathRooted(fromEnv)
                    ? fromEnv
                    : Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
            }
        }

        /// <summary>
        /// %NPU_DICTATE_HOME% when set (the sidecar's own override for tests and portable use),
        /// otherwise %APPDATA%\npu-dictate, matching npu_dictate.config.app_dir().
        /// </summary>
        public static string DirectoryPath
        {
            get
            {
                string home = Environment.GetEnvironmentVariable("NPU_DICTATE_HOME");

                return !string.IsNullOrWhiteSpace(home)
                    ? home
                    : Path.Combine(AppDataRoot, "npu-dictate");
            }
        }

        public static string FilePath => Path.Combine(DirectoryPath, "config.json");

        public static string LogsDirectory => Path.Combine(DirectoryPath, "logs");

        /// <summary>The defaults from SPEC §5.9, used when the file has to be created.</summary>
        public static JsonObject CreateDefaults() => new()
        {
            ["hotkey"] = "ctrl+alt+v",
            ["model_dir"] = @"C:\npu\whisper-base-int8",
            ["models_root"] = @"C:\npu",
            ["device"] = "NPU",
            ["cache_dir"] = @"C:\npu\npu_cache",
            ["language"] = "en",
            ["mic_device"] = null,
            ["silence_ms"] = 700,
            ["partial_interval_ms"] = 400,
            ["type_delay_ms"] = 8,
            ["leading_space"] = true,
            ["fix_mid_sentence_caps"] = true,
            ["hallucination_phrases"] = new JsonArray("Thank you.", "Thanks for watching!", "you", "."),
            ["debug_save_audio"] = false,
            ["overlay_pos"] = null,
            ["show_splash_on_launch"] = true,
            ["idle_unload_minutes"] = 15,
            ["theme"] = "auto"
        };

        /// <summary>Reads the file. Null when it is missing or not a JSON object.</summary>
        public static JsonObject TryRead()
        {
            lock (fileGate)
            {
                try
                {
                    if (!File.Exists(FilePath))
                    {
                        return null;
                    }

                    return JsonNode.Parse(File.ReadAllText(FilePath, Encoding.UTF8)) as JsonObject;
                }
                catch (Exception ex)
                {
                    VoiceHostLog.Instance.Warn($"Could not read {FilePath}: {ex.Message}");
                    return null;
                }
            }
        }

        /// <summary>Queues a change. Later values for the same key win. Never blocks.</summary>
        public static void EnqueueUpdate(IReadOnlyDictionary<string, object> values)
        {
            lock (queueGate)
            {
                foreach (var pair in values)
                {
                    pendingWrites[pair.Key] = pair.Value;
                }

                if (writerRunning)
                {
                    return;
                }

                writerRunning = true;
                idle.Reset();
            }

            Task.Run(WriterLoop);
        }

        /// <summary>Blocks until queued writes are on disk (call from a background thread).</summary>
        public static bool WaitIdle(TimeSpan timeout) => idle.Wait(timeout);

        private static void WriterLoop()
        {
            while (true)
            {
                Dictionary<string, object> batch;

                lock (queueGate)
                {
                    if (pendingWrites.Count == 0)
                    {
                        writerRunning = false;
                        idle.Set();
                        return;
                    }

                    batch = pendingWrites;
                    pendingWrites = new Dictionary<string, object>(StringComparer.Ordinal);
                }

                Update(batch);
            }
        }

        private static void Update(IReadOnlyDictionary<string, object> values)
        {
            lock (fileGate)
            {
                string path = FilePath;

                try
                {
                    Directory.CreateDirectory(DirectoryPath);

                    JsonObject config = null;

                    if (File.Exists(path))
                    {
                        try
                        {
                            config = JsonNode.Parse(File.ReadAllText(path, Encoding.UTF8)) as JsonObject;
                        }
                        catch (JsonException ex)
                        {
                            VoiceHostLog.Instance.Warn($"{path} is not valid JSON ({ex.Message}); rewriting it from defaults.");
                        }
                    }

                    config ??= CreateDefaults();

                    foreach (var pair in values)
                    {
                        config[pair.Key] = ToNode(pair.Value);
                    }

                    string temp = path + "." + Environment.ProcessId + ".tmp";
                    File.WriteAllText(temp, config.ToJsonString(fileOptions) + Environment.NewLine, new UTF8Encoding(false));

                    for (int attempt = 0; ; attempt++)
                    {
                        try
                        {
                            File.Move(temp, path, overwrite: true);
                            break;
                        }
                        catch (IOException) when (attempt < 5)
                        {
                            // Another process (an editor, the antivirus) has it open for a moment.
                            Thread.Sleep(50);
                        }
                    }

                    VoiceHostLog.Instance.Debug($"Wrote {path}: {JsonSerializer.Serialize(values, JsonOptions)}");
                }
                catch (Exception ex)
                {
                    VoiceHostLog.Instance.Error($"Could not write {path}: {ex.Message}");
                }
            }
        }

        public static JsonNode ToNode(object value) => value switch
        {
            null => null,
            JsonNode node => node.DeepClone(),
            string s => JsonValue.Create(s),
            bool b => JsonValue.Create(b),
            int i => JsonValue.Create(i),
            long l => JsonValue.Create(l),
            double d => JsonValue.Create(d),
            _ => JsonValue.Create(value.ToString())
        };
    }
}
