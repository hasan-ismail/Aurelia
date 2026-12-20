// Copyright (c) 2026 Hasan Ismail and Aurelia contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

using Microsoft.Win32.SafeHandles;
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using static Aurelia.Voice.VoiceNative;

namespace Aurelia.Voice
{
    /// <summary>
    /// One run of the sidecar (<c>pythonw -m npu_dictate --managed</c>): the process inside its own
    /// kill-on-close job object, and its stdin/stdout/stderr pipes.
    /// </summary>
    /// <remarks>
    /// <para>
    /// The venv's pythonw.exe is a redirector that starts the real interpreter as a child. The
    /// redirector is created suspended, put in the job, and only then resumed, so the interpreter
    /// is born inside the job too and nothing can escape it. Closing the job handle (which happens
    /// when Aurelia's process ends, however it ends) kills both.
    /// </para>
    /// <para>
    /// The child inherits exactly three handles (its pipe ends), listed with
    /// PROC_THREAD_ATTRIBUTE_HANDLE_LIST; our ends are not inheritable. Our copies of the child's
    /// ends are closed right after CreateProcess, so EOF arrives when the child exits, and the
    /// child sees EOF on stdin when we close our end.
    /// </para>
    /// <para>
    /// Threads: a stdout reader (one JSON line at a time, raised as <see cref="LineReceived"/>), a
    /// stderr reader (kept as a short tail for error messages, and logged), a writer fed by a
    /// <see cref="BlockingCollection{T}"/>, and a waiter that raises <see cref="Exited"/> once the
    /// process has ended and both readers have drained. Nothing here blocks the caller.
    /// </para>
    /// </remarks>
    internal sealed class SidecarProcess
    {
        private const int StderrTailLines = 60;

        private static int lastInstanceNumber;

        private static readonly UTF8Encoding Utf8 = new(false);

        private readonly string executable;
        private readonly string arguments;
        private readonly string workingDirectory;
        private readonly IReadOnlyDictionary<string, string> environment;
        private readonly VoiceHostLog log = VoiceHostLog.Instance;

        private readonly BlockingCollection<string> outgoing = new(new ConcurrentQueue<string>());
        private readonly object stderrGate = new();
        private readonly Queue<string> stderrTail = new();
        private readonly ManualResetEventSlim exited = new(false);

        private JobObject job;
        private SafeProcessHandle process;
        private FileStream stdin;
        private SafeFileHandle stdoutRead;
        private SafeFileHandle stderrRead;
        private Thread stdoutThread;
        private Thread stderrThread;

        private volatile bool stopRequested;
        private int quitSent;

        public SidecarProcess(string executable, string arguments, string workingDirectory,
            IReadOnlyDictionary<string, string> environment)
        {
            this.executable = executable;
            this.arguments = arguments;
            this.workingDirectory = workingDirectory;
            this.environment = environment;
            Number = Interlocked.Increment(ref lastInstanceNumber);
        }

        /// <summary>Raised on the stdout reader thread for each non-empty line.</summary>
        public event Action<SidecarProcess, string> LineReceived;

        /// <summary>Raised once on a background thread, after the process ended and output drained.</summary>
        public event Action<SidecarProcess, int> Exited;

        /// <summary>Counts runs within this Aurelia session, for the log.</summary>
        public int Number { get; }

        /// <summary>PID of the redirector we started (the interpreter's PID arrives in "hello").</summary>
        public int ProcessId { get; private set; }

        public int ExitCode { get; private set; }

        public bool HasExited => exited.IsSet;

        /// <summary>True once we asked it to quit; an exit after that is never a crash.</summary>
        public bool StopRequested => stopRequested;

        /// <summary>The last non-empty line the sidecar wrote to stderr (a traceback's last line).</summary>
        public string LastErrorLine
        {
            get
            {
                lock (stderrGate)
                {
                    return stderrTail.LastOrDefault(l => !string.IsNullOrWhiteSpace(l))?.Trim();
                }
            }
        }

        /// <summary>Starts the process. Throws <see cref="Win32Exception"/> if it can't.</summary>
        public void Start()
        {
            var security = new SECURITY_ATTRIBUTES
            {
                nLength = Marshal.SizeOf<SECURITY_ATTRIBUTES>(),
                bInheritHandle = true
            };

            SafeFileHandle inRead = null, inWrite = null, outRead = null, outWrite = null, errRead = null, errWrite = null;
            IntPtr attributeList = IntPtr.Zero, handleList = IntPtr.Zero, environmentBlock = IntPtr.Zero;
            bool attributeListInitialized = false;
            bool started = false;
            var info = default(PROCESS_INFORMATION);

            try
            {
                job = new JobObject();

                CreatePipeOrThrow(ref security, out inRead, out inWrite);
                CreatePipeOrThrow(ref security, out outRead, out outWrite);
                CreatePipeOrThrow(ref security, out errRead, out errWrite);

                // Only the child's ends may be inherited. If it inherited our end of stdin, it
                // would hold its own stdin open and never see EOF.
                ClearInheritance(inWrite);
                ClearInheritance(outRead);
                ClearInheritance(errRead);

                // ...and of everything inheritable in Aurelia, it gets exactly these three.
                IntPtr size = IntPtr.Zero;
                InitializeProcThreadAttributeList(IntPtr.Zero, 1, 0, ref size);
                attributeList = Marshal.AllocHGlobal(size);

                if (!InitializeProcThreadAttributeList(attributeList, 1, 0, ref size))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "InitializeProcThreadAttributeList failed");
                }

                attributeListInitialized = true;

                handleList = Marshal.AllocHGlobal(3 * IntPtr.Size);
                Marshal.WriteIntPtr(handleList, 0 * IntPtr.Size, inRead.DangerousGetHandle());
                Marshal.WriteIntPtr(handleList, 1 * IntPtr.Size, outWrite.DangerousGetHandle());
                Marshal.WriteIntPtr(handleList, 2 * IntPtr.Size, errWrite.DangerousGetHandle());

                if (!UpdateProcThreadAttribute(attributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                        handleList, new IntPtr(3 * IntPtr.Size), IntPtr.Zero, IntPtr.Zero))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "UpdateProcThreadAttribute failed");
                }

                var startup = new STARTUPINFOEX();
                startup.StartupInfo.cb = Marshal.SizeOf<STARTUPINFOEX>();
                startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
                startup.StartupInfo.hStdInput = inRead.DangerousGetHandle();
                startup.StartupInfo.hStdOutput = outWrite.DangerousGetHandle();
                startup.StartupInfo.hStdError = errWrite.DangerousGetHandle();
                startup.lpAttributeList = attributeList;

                environmentBlock = Marshal.StringToHGlobalUni(BuildEnvironmentBlock(environment));

                char[] commandLine = ("\"" + executable + "\" " + arguments + "\0").ToCharArray();

                const uint flags = CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT |
                                   EXTENDED_STARTUPINFO_PRESENT;

                if (!CreateProcess(executable, commandLine, IntPtr.Zero, IntPtr.Zero, true, flags,
                        environmentBlock, workingDirectory, ref startup, out info))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error());
                }

                // Into the job before it runs a single instruction, so its child is born inside.
                try
                {
                    job.Assign(info.hProcess);
                }
                catch
                {
                    TerminateProcess(info.hProcess, 1);
                    throw;
                }

                if (ResumeThread(info.hThread) == uint.MaxValue)
                {
                    int error = Marshal.GetLastWin32Error();
                    TerminateProcess(info.hProcess, 1);
                    throw new Win32Exception(error, "ResumeThread failed");
                }

                process = new SafeProcessHandle(info.hProcess, ownsHandle: true);
                info.hProcess = IntPtr.Zero;
                ProcessId = info.dwProcessId;
                started = true;
            }
            finally
            {
                if (info.hThread != IntPtr.Zero)
                {
                    CloseHandle(info.hThread);
                }

                if (info.hProcess != IntPtr.Zero)
                {
                    CloseHandle(info.hProcess);
                }

                if (attributeListInitialized)
                {
                    DeleteProcThreadAttributeList(attributeList);
                }

                if (attributeList != IntPtr.Zero) Marshal.FreeHGlobal(attributeList);
                if (handleList != IntPtr.Zero) Marshal.FreeHGlobal(handleList);
                if (environmentBlock != IntPtr.Zero) Marshal.FreeHGlobal(environmentBlock);

                // The child has its own copies now. Ours must go, or EOF would never arrive.
                inRead?.Dispose();
                outWrite?.Dispose();
                errWrite?.Dispose();

                if (!started)
                {
                    inWrite?.Dispose();
                    outRead?.Dispose();
                    errRead?.Dispose();
                    job?.Dispose();
                }
            }

            stdin = new FileStream(inWrite, FileAccess.Write, 1, false);
            stdoutRead = outRead;
            stderrRead = errRead;

            stdoutThread = StartThread(ReadStdout, $"Aurelia Voice #{Number} stdout");
            stderrThread = StartThread(ReadStderr, $"Aurelia Voice #{Number} stderr");
            StartThread(WriteStdin, $"Aurelia Voice #{Number} stdin");
            StartThread(WaitForExit, $"Aurelia Voice #{Number} waiter");
        }

        /// <summary>Queues one JSON line for the sidecar's stdin. Never blocks; dropped after quit.</summary>
        public void Send(string line)
        {
            if (outgoing.IsAddingCompleted)
            {
                return;
            }

            try
            {
                outgoing.Add(line);
            }
            catch (InvalidOperationException)
            {
                // Completed between the check and the add: we are quitting anyway.
            }
        }

        /// <summary>
        /// Marks the exit as ours, sends {"cmd":"quit"} and closes stdin once it is written (the
        /// sidecar also quits on EOF). Returns immediately.
        /// </summary>
        public void RequestStop()
        {
            stopRequested = true;

            if (Interlocked.Exchange(ref quitSent, 1) == 0)
            {
                Send("{\"cmd\":\"quit\"}");
                outgoing.CompleteAdding();
            }
        }

        /// <summary>
        /// <see cref="RequestStop"/>, waits up to <paramref name="grace"/> for a clean exit, then
        /// kills the job. Blocks for at most <paramref name="grace"/>: call it off the UI thread.
        /// </summary>
        public void Stop(TimeSpan grace)
        {
            RequestStop();

            if (!exited.Wait(grace))
            {
                log.Warn($"Sidecar #{Number} (pid {ProcessId}) did not quit within {grace.TotalSeconds:0.#} s; terminating its job.");
                Kill();
            }
        }

        /// <summary>Kills the redirector and the interpreter. Returns immediately.</summary>
        public void Kill()
        {
            try
            {
                job?.Terminate(1);
            }
            catch (ObjectDisposedException)
            {
                // Already gone.
            }
        }

        /// <summary>IDs of the processes in this run's job, for the log.</summary>
        public int[] GetJobProcessIds()
        {
            try
            {
                return job?.GetProcessIds() ?? Array.Empty<int>();
            }
            catch (ObjectDisposedException)
            {
                return Array.Empty<int>();
            }
        }

        private void ReadStdout()
        {
            try
            {
                using var stream = new FileStream(stdoutRead, FileAccess.Read, 4096, false);
                using var reader = new StreamReader(stream, Utf8, false, 4096);

                string line;
                while ((line = reader.ReadLine()) != null)
                {
                    if (line.Length == 0)
                    {
                        continue;
                    }

                    try
                    {
                        LineReceived?.Invoke(this, line);
                    }
                    catch (Exception ex)
                    {
                        log.Error($"Sidecar #{Number}: handling a line failed: {ex}");
                    }
                }
            }
            catch (Exception ex)
            {
                log.Debug($"Sidecar #{Number}: stdout reader stopped: {ex.Message}");
            }
        }

        private void ReadStderr()
        {
            try
            {
                using var stream = new FileStream(stderrRead, FileAccess.Read, 4096, false);
                using var reader = new StreamReader(stream, Utf8, false, 4096);

                string line;
                while ((line = reader.ReadLine()) != null)
                {
                    lock (stderrGate)
                    {
                        stderrTail.Enqueue(line);

                        while (stderrTail.Count > StderrTailLines)
                        {
                            stderrTail.Dequeue();
                        }
                    }

                    log.Stderr($"#{Number} {line}");
                }
            }
            catch (Exception ex)
            {
                log.Debug($"Sidecar #{Number}: stderr reader stopped: {ex.Message}");
            }
        }

        private void WriteStdin()
        {
            try
            {
                foreach (string line in outgoing.GetConsumingEnumerable())
                {
                    byte[] bytes = Utf8.GetBytes(line + "\n");
                    stdin.Write(bytes, 0, bytes.Length);
                    stdin.Flush();
                }
            }
            catch (Exception ex) when (ex is IOException or ObjectDisposedException)
            {
                // The sidecar is gone (broken pipe). The waiter reports the exit.
                log.Debug($"Sidecar #{Number}: stdin closed: {ex.Message}");
            }
            finally
            {
                try
                {
                    stdin.Dispose();
                }
                catch
                {
                    // Nothing useful to do.
                }
            }
        }

        private void WaitForExit()
        {
            WaitForSingleObject(process, INFINITE);
            GetExitCodeProcess(process, out uint code);
            ExitCode = unchecked((int)code);
            exited.Set();

            // The redirector has gone. Make sure the interpreter (and anything it started) went too.
            Kill();

            // Let the readers drain, so every line the sidecar wrote before exiting (quit_requested,
            // the end of a traceback) is handled before the exit is.
            stdoutThread?.Join(1500);
            stderrThread?.Join(500);

            // A request to stop makes the writer close stdin; make sure it ends if nobody asked.
            if (!outgoing.IsAddingCompleted)
            {
                try
                {
                    outgoing.CompleteAdding();
                }
                catch (InvalidOperationException)
                {
                }
            }

            try
            {
                Exited?.Invoke(this, ExitCode);
            }
            catch (Exception ex)
            {
                log.Error($"Sidecar #{Number}: exit handler failed: {ex}");
            }

            job.Dispose();
            process.Dispose();
        }

        private static Thread StartThread(ThreadStart body, string name)
        {
            var thread = new Thread(body) { IsBackground = true, Name = name };
            thread.Start();
            return thread;
        }

        private static void CreatePipeOrThrow(ref SECURITY_ATTRIBUTES security, out SafeFileHandle read, out SafeFileHandle write)
        {
            if (!CreatePipe(out read, out write, ref security, 0))
            {
                throw new Win32Exception(Marshal.GetLastWin32Error(), "CreatePipe failed");
            }
        }

        private static void ClearInheritance(SafeFileHandle handle)
        {
            if (!SetHandleInformation(handle, HANDLE_FLAG_INHERIT, 0))
            {
                throw new Win32Exception(Marshal.GetLastWin32Error(), "SetHandleInformation failed");
            }
        }

        /// <summary>A CREATE_UNICODE_ENVIRONMENT block: "NAME=value\0" sorted by name, then "\0".</summary>
        private static string BuildEnvironmentBlock(IReadOnlyDictionary<string, string> variables)
        {
            var block = new StringBuilder();

            foreach (var pair in variables.OrderBy(p => p.Key, StringComparer.OrdinalIgnoreCase))
            {
                if (string.IsNullOrEmpty(pair.Key) || pair.Key.IndexOf('=', 1) >= 0 || pair.Value == null)
                {
                    continue;
                }

                block.Append(pair.Key).Append('=').Append(pair.Value).Append('\0');
            }

            // StringToHGlobalUni adds the final terminator, making the block end in "\0\0".
            if (block.Length == 0)
            {
                block.Append('\0');
            }

            return block.ToString();
        }
    }
}
