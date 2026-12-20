using System;
using System.Diagnostics;
using System.Management;

namespace Aurelia.Core.Utilities
{
    /// <summary>
    /// Raises <see cref="Changed"/> whenever the built-in panel's brightness changes, whoever
    /// changed it (WmiMonitorBrightnessEvent).
    /// </summary>
    public class BrightnessWatcher
    {
        private readonly ManagementEventWatcher watcher;

        private readonly object gate = new();

        private bool isRunning;

        public event EventHandler<BrightnessChangedEventArgs> Changed;

        public BrightnessWatcher()
        {
            try
            {
                var scope = new ManagementScope("root\\WMI");
                var query = new WqlEventQuery("SELECT * FROM WmiMonitorBrightnessEvent");
                watcher = new ManagementEventWatcher(scope, query);
                watcher.EventArrived += new EventArrivedEventHandler(HandleEvent);
            }
            catch (ManagementException managementException)
            {
                Debug.WriteLine($"{nameof(BrightnessWatcher)}: " + managementException.Message);
            }
        }

        /// <summary>Starts watching. Safe to call when already started.</summary>
        public void Start()
        {
            lock (gate)
            {
                // The watcher is null when WMI refused the query in the constructor.
                if (watcher == null || isRunning)
                {
                    return;
                }

                try
                {
                    watcher.Start();
                    isRunning = true;
                }
                catch (Exception exception) when (exception is ManagementException or UnauthorizedAccessException or System.Runtime.InteropServices.COMException)
                {
                    Debug.WriteLine($"{nameof(BrightnessWatcher)}: " + exception.Message);
                }
            }
        }

        /// <summary>Stops watching. Safe to call when already stopped.</summary>
        public void Stop()
        {
            lock (gate)
            {
                if (watcher == null || !isRunning)
                {
                    return;
                }

                try
                {
                    watcher.Stop();
                }
                catch (Exception exception) when (exception is ManagementException or System.Runtime.InteropServices.COMException)
                {
                    Debug.WriteLine($"{nameof(BrightnessWatcher)}: " + exception.Message);
                }

                isRunning = false;
            }
        }

        private void HandleEvent(object sender, EventArrivedEventArgs e)
        {
            // An event without a usable level tells us nothing, and must neither crash the WMI
            // thread nor be read as zero - that would dim every linked display to its minimum.
            int value;

            try
            {
                object raw = e.NewEvent?.Properties["Brightness"]?.Value;

                if (raw == null)
                {
                    return;
                }

                value = Convert.ToInt32(raw);
            }
            catch (Exception exception) when (exception is ManagementException or FormatException or InvalidCastException or OverflowException)
            {
                Debug.WriteLine($"{nameof(BrightnessWatcher)}: " + exception.Message);
                return;
            }

            Changed?.Invoke(this, new BrightnessChangedEventArgs(value));
        }
    }

    public class BrightnessChangedEventArgs : EventArgs
    {
        public BrightnessChangedEventArgs(int newValue)
        {
            NewValue = newValue;
        }

        public int NewValue { get; set; }
    }
}
