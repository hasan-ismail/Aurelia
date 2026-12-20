// Copyright (c) 2026 Hasan Ismail and Aurelia contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

using System;
using System.Collections.Concurrent;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;

namespace Aurelia.Voice
{
    /// <summary>
    /// %LOCALAPPDATA%\&lt;AppName&gt;\voice-host.log: the sidecar's lifecycle as Aurelia saw it (start, pid,
    /// exit code, restarts), its stderr (Python tracebacks), and protocol traffic at debug level.
    /// </summary>
    /// <remarks>
    /// Callers only enqueue; one background thread does the file I/O, so logging is safe from the
    /// UI thread. The file rotates to voice-host.log.1 at about 1 MB. Debug lines are written in
    /// Debug builds, or when the AURELIA_VOICE_DEBUG environment variable is 1.
    /// </remarks>
    internal sealed class VoiceHostLog
    {
        private const long MaxBytes = 1024 * 1024;

        private static readonly Lazy<VoiceHostLog> instance = new(() => new VoiceHostLog());

        public static VoiceHostLog Instance => instance.Value;

        private readonly BlockingCollection<string> queue = new(new ConcurrentQueue<string>(), 10_000);
        private readonly string path;
        private int pending;

        private VoiceHostLog()
        {
            path = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                Program.AppName,
                "voice-host.log");

#if DEBUG
            DebugEnabled = true;
#else
            DebugEnabled = Environment.GetEnvironmentVariable("AURELIA_VOICE_DEBUG") == "1";
#endif

            var thread = new Thread(WriterLoop)
            {
                IsBackground = true,
                Name = "Aurelia Voice log writer",
                Priority = ThreadPriority.BelowNormal
            };
            thread.Start();
        }

        public string FilePath => path;

        public bool DebugEnabled { get; }

        public void Info(string message) => Write("INFO ", message);

        public void Warn(string message) => Write("WARN ", message);

        public void Error(string message) => Write("ERROR", message);

        public void Stderr(string line) => Write("PY   ", line);

        public void Debug(string message)
        {
            if (DebugEnabled)
            {
                Write("DEBUG", message);
            }
        }

        /// <summary>Waits until everything queued so far is on disk, or the timeout passes.</summary>
        public void Flush(TimeSpan timeout)
        {
            var deadline = DateTime.UtcNow + timeout;

            while (Volatile.Read(ref pending) > 0 && DateTime.UtcNow < deadline)
            {
                Thread.Sleep(10);
            }
        }

        private void Write(string level, string message)
        {
            string line = string.Create(CultureInfo.InvariantCulture,
                $"{DateTime.Now:yyyy-MM-dd HH:mm:ss.fff} {level} {message}");

            Interlocked.Increment(ref pending);

            if (!queue.TryAdd(line))
            {
                // A flood (e.g. a sidecar spewing to stderr) drops lines rather than growing memory.
                Interlocked.Decrement(ref pending);
            }
        }

        private void WriterLoop()
        {
            var batch = new StringBuilder();

            while (true)
            {
                string first;

                try
                {
                    first = queue.Take();
                }
                catch (InvalidOperationException)
                {
                    return;
                }

                int count = 1;
                batch.Clear().AppendLine(first);

                while (count < 500 && queue.TryTake(out string next))
                {
                    batch.AppendLine(next);
                    count++;
                }

                try
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(path));

                    var info = new FileInfo(path);
                    if (info.Exists && info.Length > MaxBytes)
                    {
                        File.Move(path, path + ".1", overwrite: true);
                    }

                    File.AppendAllText(path, batch.ToString(), new UTF8Encoding(false));
                }
                catch
                {
                    // Logging must never take the host down.
                }
                finally
                {
                    Interlocked.Add(ref pending, -count);
                }
            }
        }
    }
}
