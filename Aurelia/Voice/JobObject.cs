// Copyright (c) 2026 Hasan Ismail and Aurelia contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using static Aurelia.Voice.VoiceNative;

namespace Aurelia.Voice
{
    /// <summary>
    /// A Win32 job object that kills every process in it when its handle closes. Aurelia holds the
    /// handle, so however Aurelia ends (exit, crash, Task Manager) the sidecar ends with it.
    /// </summary>
    /// <remarks>
    /// Children of a process in the job are created inside the job as well, which is what makes
    /// this work with the venv's pythonw.exe: it is only a redirector that starts the real
    /// interpreter as its child. The job allows no breakaway, so neither can leave it.
    /// </remarks>
    internal sealed class JobObject : IDisposable
    {
        private readonly SafeJobHandle handle;

        public JobObject()
        {
            handle = CreateJobObject(IntPtr.Zero, null);

            if (handle.IsInvalid)
            {
                throw new Win32Exception(Marshal.GetLastWin32Error(), "CreateJobObject failed");
            }

            var info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            {
                BasicLimitInformation = new JOBOBJECT_BASIC_LIMIT_INFORMATION
                {
                    // KILL_ON_JOB_CLOSE is the point of the job. DIE_ON_UNHANDLED_EXCEPTION stops a
                    // crashed interpreter from sitting behind a WER dialog instead of exiting, so the
                    // restart policy sees the crash straight away.
                    LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
                }
            };

            if (!SetInformationJobObject(handle, JobObjectExtendedLimitInformation, ref info, Marshal.SizeOf(info)))
            {
                int error = Marshal.GetLastWin32Error();
                handle.Dispose();
                throw new Win32Exception(error, "SetInformationJobObject failed");
            }
        }

        public void Assign(IntPtr processHandle)
        {
            if (!AssignProcessToJobObject(handle, processHandle))
            {
                throw new Win32Exception(Marshal.GetLastWin32Error(), "AssignProcessToJobObject failed");
            }
        }

        /// <summary>Kills every process in the job. Returns immediately; the kill is asynchronous.</summary>
        public void Terminate(uint exitCode = 1)
        {
            if (!handle.IsClosed)
            {
                TerminateJobObject(handle, exitCode);
            }
        }

        /// <summary>IDs of the processes currently in the job (the redirector and the interpreter).</summary>
        public int[] GetProcessIds()
        {
            if (handle.IsClosed)
            {
                return Array.Empty<int>();
            }

            const int capacity = 32;
            int headerSize = 2 * sizeof(uint);
            int size = headerSize + capacity * IntPtr.Size;
            IntPtr buffer = Marshal.AllocHGlobal(size);

            try
            {
                if (!QueryInformationJobObject(handle, JobObjectBasicProcessIdList, buffer, size, IntPtr.Zero))
                {
                    return Array.Empty<int>();
                }

                int count = Marshal.ReadInt32(buffer, sizeof(uint));
                count = Math.Min(count, capacity);

                var ids = new int[count];
                for (int i = 0; i < count; i++)
                {
                    ids[i] = (int)Marshal.ReadIntPtr(buffer, headerSize + i * IntPtr.Size);
                }

                return ids;
            }
            finally
            {
                Marshal.FreeHGlobal(buffer);
            }
        }

        /// <summary>Closes the handle, which also kills anything still in the job.</summary>
        public void Dispose() => handle.Dispose();
    }
}
