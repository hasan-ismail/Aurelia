using System;
using System.Collections.Generic;
using System.Linq;
using System.Management;
using System.Threading;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using Aurelia.Core.Interop;

namespace Aurelia.Core.Display
{
    public abstract class BrightnessController : ObservableObject, IDisposable
    {
        #region Properties

        private DisplayMonitor associatedDisplayMonitor;

        public DisplayMonitor AssociatedDisplayMonitor
        {
            get => associatedDisplayMonitor;
            internal set => SetProperty(ref associatedDisplayMonitor, value);
        }

        private double minimum = 0.0;

        public double Minimum
        {
            get => minimum;
            protected set => SetProperty(ref minimum, value);
        }

        private double maximum = 100.0;

        public double Maximum
        {
            get => maximum;
            protected set => SetProperty(ref maximum, value);
        }

        private double brightness = 0.0;

        /// <summary>
        /// The display's level, in its own <see cref="Minimum"/>-<see cref="Maximum"/> range.
        /// Setting it writes to the display (in the background, coalesced - see
        /// <see cref="RequestWrite"/>); <see cref="UpdateBrightness"/> changes it without writing.
        /// </summary>
        public double Brightness
        {
            get => brightness;
            set
            {
                value = Math.Min(Math.Max(minimum, value), maximum);
                if (SetProperty(ref brightness, value))
                {
                    RequestWrite(value);
                }
            }
        }

        #endregion

        /// <remarks>
        /// Deliberately does no work. It used to read the level through the virtual
        /// <see cref="GetBrightness"/> and assign it through the <see cref="Brightness"/> setter,
        /// which ran before the subclass constructor had set its range or device handle, and wrote
        /// the value straight back to the display on every start. Subclasses now read the level
        /// once they are fully set up and seed it with <see cref="InitializeBrightness"/>, which
        /// never writes.
        /// </remarks>
        protected BrightnessController()
        {
        }

        internal abstract double GetBrightness();

        /// <summary>Writes <paramref name="value"/> to the hardware. Runs on a background thread.</summary>
        internal abstract void SetBrightness(double value);

        /// <summary>Seeds the level read from the display at creation, without writing it back.</summary>
        protected void InitializeBrightness(double value) => UpdateBrightness(value);

        /// <summary>
        /// Reflects a level the display already has - one it reported, or one read from it -
        /// without writing anything.
        /// </summary>
        internal void UpdateBrightness(double value)
        {
            value = Math.Min(Math.Max(minimum, value), maximum);
            SetProperty(ref brightness, value, nameof(Brightness));
        }

        /// <summary>Where <paramref name="level"/> sits in this display's range, as 0-100.</summary>
        public double ToPercent(double level)
        {
            double range = maximum - minimum;
            return range <= 0 ? 0.0 : Math.Min(Math.Max((level - minimum) / range * 100.0, 0.0), 100.0);
        }

        /// <summary>The level that is <paramref name="percent"/> (0-100) of the way through this display's range.</summary>
        public double FromPercent(double percent)
        {
            percent = Math.Min(Math.Max(percent, 0.0), 100.0);
            return minimum + (percent / 100.0 * (maximum - minimum));
        }

        #region Coalesced writes

        // Hardware writes are slow - a DDC/CI write takes 50-100 ms, and a WMI call is not free
        // either - while a slider drag or a held Fn key asks for a new level every few
        // milliseconds. Writing each one in turn would build a backlog the display keeps
        // replaying long after the user has stopped, and doing it on the UI thread would make
        // the slider stutter. Instead each controller keeps only the latest requested level and a
        // single background loop writes it: requests that arrive mid-write overwrite the pending
        // value, so there is never more than one write outstanding and the last one always wins.

        private readonly object writeGate = new();
        private readonly object hardwareGate = new();
        private double pendingWrite;
        private bool hasPendingWrite;
        private bool isWriterRunning;
        private volatile bool isDisposed;

        /// <summary>
        /// How long the writer waits before each write, so a burst of requests collapses into one
        /// write of the latest value. Zero writes as soon as the previous write has finished.
        /// </summary>
        protected virtual int WriteDelayMilliseconds => 0;

        private void RequestWrite(double value)
        {
            lock (writeGate)
            {
                if (isDisposed)
                {
                    return;
                }

                pendingWrite = value;
                hasPendingWrite = true;

                if (isWriterRunning)
                {
                    return;
                }

                isWriterRunning = true;
            }

            Task.Run(WriteLoop);
        }

        private void WriteLoop()
        {
            while (true)
            {
                int delay = WriteDelayMilliseconds;
                if (delay > 0)
                {
                    Thread.Sleep(delay);
                }

                double value;

                lock (writeGate)
                {
                    if (!hasPendingWrite || isDisposed)
                    {
                        isWriterRunning = false;
                        return;
                    }

                    value = pendingWrite;
                    hasPendingWrite = false;
                }

                // Held across the write so Dispose cannot release the device handle mid-call.
                lock (hardwareGate)
                {
                    if (isDisposed)
                    {
                        continue;
                    }

                    try
                    {
                        SetBrightness(value);
                    }
                    catch
                    {
                        // A display that stops answering (unplugged, asleep) must not take the
                        // writer down; the next request simply tries again.
                    }
                }
            }
        }

        #endregion

        /// <summary>Releases the device. Called with no write in progress.</summary>
        protected virtual void ReleaseDevice()
        {
        }

        protected virtual void Dispose(bool disposing)
        {
            lock (writeGate)
            {
                if (isDisposed)
                {
                    return;
                }

                isDisposed = true;
                hasPendingWrite = false;
            }

            lock (hardwareGate)
            {
                ReleaseDevice();
            }
        }

        ~BrightnessController()
        {
            Dispose(false);
        }

        public void Dispose()
        {
            Dispose(true);
            GC.SuppressFinalize(this);
        }
    }

    public class MockBrightnessController : BrightnessController
    {
        public MockBrightnessController()
        {
            InitializeBrightness(GetBrightness());
        }

        internal override double GetBrightness()
        {
            return new Random().NextDouble() * 100.0;
        }

        internal override void SetBrightness(double value)
        {
        }
    }

    /// <summary>The laptop's own panel, driven through WMI (WmiMonitorBrightnessMethods).</summary>
    public class BuiltInDisplayBrightnessController : BrightnessController
    {
        /// <summary>
        /// How long a level this controller wrote is remembered, so the brightness event Windows
        /// raises for it is recognised as our own write rather than a change made elsewhere.
        /// Those events normally arrive within tens of milliseconds.
        /// </summary>
        private const long EchoWindowMilliseconds = 1500;

        private readonly byte[] levels;

        private readonly object recentWritesGate = new();

        private readonly List<(int Level, long Time)> recentWrites = new();

        internal BuiltInDisplayBrightnessController(byte[] levels)
        {
            // "Level" lists the brightness percentages the panel supports. The range is the
            // lowest to the highest of them - it used to take the array's last index as the
            // maximum, which mixed an index with a level and only worked when the panel happened
            // to list every value from 0 to 100.
            this.levels = levels.Length > 0 ? levels.Distinct().OrderBy(x => x).ToArray() : levels;

            if (this.levels.Length > 1)
            {
                Maximum = this.levels[^1];
                Minimum = this.levels[0];
            }

            InitializeBrightness(GetBrightness());
        }

        internal override double GetBrightness()
        {
            try
            {
                var s = new ManagementScope("root\\WMI");
                var q = new SelectQuery("WmiMonitorBrightness");
                using var mos = new ManagementObjectSearcher(s, q);
                using var moc = mos.Get();

                foreach (var managementBaseObject in moc)
                {
                    return Convert.ToDouble(managementBaseObject.GetPropertyValue("CurrentBrightness"));
                }
            }
            catch { }

            return Brightness;
        }

        internal override void SetBrightness(double value)
        {
            int level = SnapToSupportedLevel(value);

            // Remembered before the call: the event can arrive before the call returns.
            RememberWrite(level);

            try
            {
                var s = new ManagementScope("root\\WMI");
                var q = new SelectQuery("WmiMonitorBrightnessMethods");
                using var mos = new ManagementObjectSearcher(s, q);
                using var moc = mos.Get();

                foreach (var managementBaseObject in moc)
                {
                    using var o = (ManagementObject)managementBaseObject;
                    o.InvokeMethod("WmiSetBrightness", new object[]
                    {
                        uint.MaxValue,
                        (byte)level
                    });
                }
            }
            catch { }
        }

        /// <summary>
        /// Takes in a level the panel reported through WmiMonitorBrightnessEvent.
        /// </summary>
        /// <returns>
        /// False when it is just the echo of a level this controller wrote itself, or no change
        /// at all - in which case nothing is updated, so a slider drag is not pulled back by the
        /// late events of its own earlier writes. True when the level changed elsewhere (Fn keys,
        /// Windows, another app) and <see cref="BrightnessController.Brightness"/> now reflects it.
        /// </returns>
        internal bool ReportBrightness(int level)
        {
            if (IsEchoOfOwnWrite(level) || (int)Math.Round(Brightness) == level)
            {
                return false;
            }

            UpdateBrightness(level);
            return true;
        }

        private int SnapToSupportedLevel(double value)
        {
            int rounded = (int)Math.Round(Math.Min(Math.Max(value, 0.0), 100.0));

            if (levels.Length == 0)
            {
                return rounded;
            }

            int best = levels[0];
            foreach (byte level in levels)
            {
                if (Math.Abs(level - rounded) < Math.Abs(best - rounded))
                {
                    best = level;
                }
            }

            return best;
        }

        private void RememberWrite(int level)
        {
            long now = Environment.TickCount64;

            lock (recentWritesGate)
            {
                recentWrites.RemoveAll(x => now - x.Time > EchoWindowMilliseconds);
                recentWrites.Add((level, now));
            }
        }

        private bool IsEchoOfOwnWrite(int level)
        {
            long now = Environment.TickCount64;

            lock (recentWritesGate)
            {
                recentWrites.RemoveAll(x => now - x.Time > EchoWindowMilliseconds);
                return recentWrites.Any(x => x.Level == level);
            }
        }
    }

    /// <summary>An external monitor, driven over DDC/CI.</summary>
    public class ExternalDisplayBrightnessController : BrightnessController
    {
        private readonly IntPtr hPhysicalMonitor;
        private double currentValue;

        internal ExternalDisplayBrightnessController(MonitorInfo info, DisplayMonitor displayMonitor)
        {
            Maximum = info.MaxValue;
            Minimum = info.MinValue;
            currentValue = info.CurrentValue;
            hPhysicalMonitor = info.Handle;
            AssociatedDisplayMonitor = displayMonitor;

            // The level was just read from the monitor; seeding it must not write it back.
            InitializeBrightness(currentValue);
        }

        /// <summary>
        /// DDC/CI is slow and some monitors misbehave when commands arrive back to back, so
        /// requests are gathered for a moment and only the latest is sent.
        /// </summary>
        protected override int WriteDelayMilliseconds => 50;

        internal override double GetBrightness()
        {
            return currentValue;
        }

        internal override void SetBrightness(double value)
        {
            uint level = (uint)Math.Round(value);

            if (NativeMethods.SetMonitorBrightness(hPhysicalMonitor, level))
            {
                currentValue = level;
            }
        }

        protected override void ReleaseDevice()
        {
            NativeMethods.DestroyPhysicalMonitor(hPhysicalMonitor);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                AssociatedDisplayMonitor = null;
            }

            base.Dispose(disposing);
        }
    }

    internal class MonitorInfo
    {
        public uint MinValue { get; set; }
        public uint MaxValue { get; set; }
        public IntPtr Handle { get; set; }
        public uint CurrentValue { get; set; }
    }
}
