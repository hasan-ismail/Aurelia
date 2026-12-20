using CommunityToolkit.Mvvm.ComponentModel;
using Aurelia.Core.Utilities;
using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Linq;
using System.Management;
using System.Windows;
using static Aurelia.Core.Interop.NativeMethods;

namespace Aurelia.Core.Display
{
    /// <summary>
    /// Owns a brightness controller per display that can be dimmed, and drives them all from one
    /// level: the flyout has a single slider, and every display follows it.
    /// </summary>
    /// <remarks>
    /// The built-in panel is driven through WMI. On a dual-screen laptop such as the ASUS
    /// Zenbook Duo the second panel has no brightness interface of its own (no WMI, and DDC/CI
    /// fails), but the vendor's utility copies every change of the first panel onto it, so
    /// driving the built-in panel moves both. External monitors are driven over DDC/CI, each set
    /// to the same percentage of its own range.
    ///
    /// When the built-in panel changes outside the app (Fn keys, Windows, the vendor's utility),
    /// the slider shows the new level and the external monitors are brought to it. Three things
    /// keep that from looping or fighting: the display that reported a change is never written
    /// back to; the built-in controller recognises the events raised by its own writes and
    /// ignores them; and every write is coalesced in the background, so a burst of changes
    /// becomes one write of the latest level rather than a queue. Nothing is written while the
    /// controllers are being created.
    /// </remarks>
    public class BrightnessManager : ObservableObject
    {
        private BrightnessWatcher brightnessWatcher;
        private byte[] validWMIBrightnessLevels;

        public bool HasInitialized { get; private set; } = false;

        public BrightnessController DefaultBrightnessController { get; private set; }

        public static BrightnessManager Instance { get; private set; }

        public ObservableCollection<BrightnessController> BrightnessControllers { get; } = new();

        #region Linked level

        private double brightness;

        /// <summary>
        /// The one brightness level the flyout shows, from 0 to 100. Setting it moves every
        /// display to that percentage of its own range.
        /// </summary>
        public double Brightness
        {
            get => brightness;
            set
            {
                value = Math.Min(Math.Max(value, 0.0), 100.0);

                if (SetProperty(ref brightness, value) && HasInitialized)
                {
                    ApplyToControllers(value, except: null);
                }
            }
        }

        /// <summary>False when no display's brightness can be controlled.</summary>
        public bool HasBrightnessControllers => BrightnessControllers.Count > 0;

        /// <summary>
        /// True while the manager itself is pushing a level to the controllers, so their own
        /// change notifications are not mistaken for changes made elsewhere and bounced back.
        /// </summary>
        private bool isApplying;

        /// <summary>The display whose level the slider shows when there is nothing newer.</summary>
        private BrightnessController referenceController;

        /// <summary>
        /// The built-in panel when there is one - its level is what Fn keys and Windows change -
        /// otherwise the first external monitor.
        /// </summary>
        private BrightnessController FindReferenceController()
        {
            return DefaultBrightnessController != null && BrightnessControllers.Contains(DefaultBrightnessController)
                ? DefaultBrightnessController
                : BrightnessControllers.FirstOrDefault();
        }

        private void ApplyToControllers(double percent, BrightnessController except)
        {
            isApplying = true;

            try
            {
                foreach (BrightnessController controller in BrightnessControllers.ToArray())
                {
                    if (!ReferenceEquals(controller, except))
                    {
                        controller.Brightness = controller.FromPercent(percent);
                    }
                }
            }
            finally
            {
                isApplying = false;
            }
        }

        /// <summary>Shows <paramref name="source"/>'s level on the slider, writing nothing.</summary>
        private void ShowLevelOf(BrightnessController source)
        {
            SetProperty(ref brightness, source.ToPercent(source.Brightness), nameof(Brightness));
        }

        private void Controller_PropertyChanged(object sender, PropertyChangedEventArgs e)
        {
            if (isApplying || e.PropertyName != nameof(BrightnessController.Brightness) || sender is not BrightnessController source)
            {
                return;
            }

            // A display changed without the manager asking: the built-in panel reported a change
            // made with the Fn keys, by Windows or by another app, or a per-display slider in the
            // settings moved one directly. Everything is linked, so the slider follows it and the
            // other displays are brought to the same level - but never the one that reported it,
            // which already has it.
            ShowLevelOf(source);
            ApplyToControllers(brightness, except: source);
        }

        private void BrightnessControllers_CollectionChanged(object sender, System.Collections.Specialized.NotifyCollectionChangedEventArgs e)
        {
            if (e.OldItems != null)
            {
                foreach (BrightnessController c in e.OldItems)
                {
                    c.PropertyChanged -= Controller_PropertyChanged;
                }
            }

            if (e.NewItems != null)
            {
                foreach (BrightnessController c in e.NewItems)
                {
                    c.PropertyChanged += Controller_PropertyChanged;
                }
            }

            // When the display the slider tracks comes or goes - at start-up, or when the laptop
            // panel is switched off - the slider takes the new one's level. That only changes
            // what the slider shows: a display that has just appeared is not written to; it
            // joins in the next time the level changes.
            BrightnessController reference = FindReferenceController();
            if (!ReferenceEquals(reference, referenceController))
            {
                referenceController = reference;

                if (reference != null)
                {
                    ShowLevelOf(reference);
                }
            }

            OnPropertyChanged(nameof(HasBrightnessControllers));
        }

        #endregion

        private BrightnessManager()
        {
            BrightnessControllers.CollectionChanged += BrightnessControllers_CollectionChanged;

            validWMIBrightnessLevels = GetValidWMIBrightnessLevels();

            if (AreWMIMethodsSupported())
            {
                brightnessWatcher = new();
                brightnessWatcher.Changed += BrightnessWatcher_Changed;
            }

            //BrightnessControllers.Add(new MockBrightnessController());
            //BrightnessControllers.Add(new MockBrightnessController());
            //BrightnessControllers.Add(new MockBrightnessController());
        }

        public static void Initialize()
        {
            Instance ??= new();

            Instance.InitializeImpl();
        }

        private void InitializeImpl()
        {
            if (!HasInitialized)
            {
                HasInitialized = true;

                foreach (var displayMonitor in DisplayManager.Instance.DisplayMonitors)
                {
                    MakeBrightnessControllersForDisplayMonitor(displayMonitor);
                }

                // Started here rather than in the constructor so that re-enabling the module
                // after Suspend (which stops it) starts it again.
                brightnessWatcher?.Start();
            }
        }

        public static void Suspend()
        {
            if (Instance == null)
                return;

            Instance.brightnessWatcher?.Stop();

            // Removed one at a time rather than with Clear(): Clear raises a Reset that carries no
            // removed items, which would leave the change handlers attached - and the built-in
            // controller, which is reused, would get a second one when it is added back.
            foreach (BrightnessController brightnessController in Instance.BrightnessControllers.ToList())
            {
                if (brightnessController is not BuiltInDisplayBrightnessController)
                    brightnessController.Dispose();

                Instance.BrightnessControllers.Remove(brightnessController);
            }

            Instance.HasInitialized = false;
        }

        private void MakeDefaultBrightnessController(DisplayMonitor displayMonitor)
        {
            if (AreWMIMethodsSupported())
            {
                bool isNew = DefaultBrightnessController == null;

                DefaultBrightnessController ??= new BuiltInDisplayBrightnessController(validWMIBrightnessLevels);
                DefaultBrightnessController.AssociatedDisplayMonitor = displayMonitor;

                if (!BrightnessControllers.Contains(DefaultBrightnessController))
                {
                    // Coming back (module re-enabled, panel switched back on): the level may have
                    // changed in the meantime. Read it before the controller rejoins the list, so
                    // picking it up is not taken for a change to pass on to the other displays.
                    if (!isNew)
                    {
                        DefaultBrightnessController.UpdateBrightness(DefaultBrightnessController.GetBrightness());
                    }

                    BrightnessControllers.Add(DefaultBrightnessController);
                }
            }
        }

        /// <summary>
        /// Checks that a monitor really honours brightness writes, by nudging it one step and
        /// reading the value back.
        /// </summary>
        /// <remarks>
        /// <c>SetMonitorBrightness</c>'s return value cannot be trusted. Some panels - the second
        /// display on an ASUS Zenbook Duo among them - report success for every write and then
        /// ignore it. That produced a slider which moved, reported no error, and changed nothing.
        ///
        /// The probe moves brightness by a single step and restores it, which is imperceptible,
        /// and on a panel that ignores writes nothing changes at all.
        /// </remarks>
        private static bool CanActuallySetBrightness(IntPtr hPhysicalMonitor, uint minValue, uint currentValue, uint maxValue)
        {
            if (maxValue <= minValue)
            {
                return false;
            }

            uint probeValue = currentValue >= maxValue ? currentValue - 1 : currentValue + 1;

            if (!SetMonitorBrightness(hPhysicalMonitor, probeValue))
            {
                return false;
            }

            uint min = 0, readBack = 0, max = 0;
            bool read = GetMonitorBrightness(hPhysicalMonitor, ref min, ref readBack, ref max);

            // Put it back however the probe went.
            SetMonitorBrightness(hPhysicalMonitor, currentValue);

            return read && readBack == probeValue;
        }

        private static BrightnessController[] CreateBrightnessControllersForDisplayMonitor(DisplayMonitor displayMonitor)
        {
            List<BrightnessController> brightnessControllers = new();

            uint physicalMonitorsCount = 0;
            if (!GetNumberOfPhysicalMonitorsFromHMONITOR(displayMonitor.HMonitor, ref physicalMonitorsCount))
            {
                return null;
            }

            var physicalMonitors = new PHYSICAL_MONITOR[physicalMonitorsCount];
            if (!GetPhysicalMonitorsFromHMONITOR(displayMonitor.HMonitor, physicalMonitorsCount, physicalMonitors))
            {
                return null;
            }

            foreach (var physicalMonitor in physicalMonitors)
            {
                uint minValue = 0, currentValue = 0, maxValue = 0;
                if (!GetMonitorBrightness(physicalMonitor.hPhysicalMonitor, ref minValue, ref currentValue, ref maxValue))
                {
                    DestroyPhysicalMonitor(physicalMonitor.hPhysicalMonitor);
                    continue;
                }

                if (!CanActuallySetBrightness(physicalMonitor.hPhysicalMonitor, minValue, currentValue, maxValue))
                {
                    DestroyPhysicalMonitor(physicalMonitor.hPhysicalMonitor);
                    continue;
                }

                MonitorInfo info = new()
                {
                    Handle = physicalMonitor.hPhysicalMonitor,
                    MinValue = minValue,
                    CurrentValue = currentValue,
                    MaxValue = maxValue,
                };

                brightnessControllers.Add(new ExternalDisplayBrightnessController(info, displayMonitor));
            }

            if (brightnessControllers.Count == 0)
                return null;

            return brightnessControllers.ToArray();
        }

        internal static void DisposeBrightnessControllerForDisplayMonitor(DisplayMonitor displayMonitor)
        {
            if (Instance == null || !Instance.HasInitialized)
                return;

            // Every controller tied to the display, built-in included: this used to look only at
            // external ones, so when the laptop panel went away its controller - and its slider -
            // stayed behind, driving a panel that was no longer there.
            var brightnessControllers = Instance.BrightnessControllers
                .Where(x => x.AssociatedDisplayMonitor == displayMonitor).ToList();

            foreach (var brightnessController in brightnessControllers)
            {
                if (brightnessController is BuiltInDisplayBrightnessController)
                {
                    // Not tied to a device handle - it drives whatever panel WMI exposes - and it
                    // is reused when the panel returns, so it is detached rather than disposed.
                    // If another built-in display is still there, it simply moves over to it.
                    var otherBuiltIn = DisplayManager.Instance?.DisplayMonitors
                        .FirstOrDefault(x => x != displayMonitor && x.IsInBuilt && !x.isStale);

                    brightnessController.AssociatedDisplayMonitor = otherBuiltIn;

                    if (otherBuiltIn == null)
                    {
                        Instance.BrightnessControllers.Remove(brightnessController);
                    }
                }
                else
                {
                    brightnessController.Dispose();
                    Instance.BrightnessControllers.Remove(brightnessController);
                }
            }
        }

        internal static void MakeBrightnessControllersForDisplayMonitor(DisplayMonitor displayMonitor)
        {
            if (Instance == null || !Instance.HasInitialized)
                return;

            if (displayMonitor.IsInBuilt)
            {
                Instance.MakeDefaultBrightnessController(displayMonitor);
                return;
            }

            DisposeBrightnessControllerForDisplayMonitor(displayMonitor);

            var brightnessControllers = CreateBrightnessControllersForDisplayMonitor(displayMonitor);

            if (brightnessControllers != null)
            {
                foreach (var brightnessController in brightnessControllers)
                {
                    Instance.BrightnessControllers.Add(brightnessController);
                }
            }
        }

        private bool AreWMIMethodsSupported()
        {
            return validWMIBrightnessLevels.Length > 0;
        }

        private byte[] GetValidWMIBrightnessLevels()
        {
            byte[] brightnessLevels = Array.Empty<byte>();

            try
            {
                var s = new ManagementScope("root\\WMI");
                var q = new SelectQuery("WmiMonitorBrightness");
                using var mos = new ManagementObjectSearcher(s, q);
                using var moc = mos.Get();

                foreach (ManagementObject managementObject in moc)
                {
                    brightnessLevels = (byte[])managementObject.GetPropertyValue("Level");
                    break;
                }
            }
            catch { }

            return brightnessLevels ?? Array.Empty<byte>();
        }

        private void BrightnessWatcher_Changed(object sender, BrightnessChangedEventArgs e)
        {
            // Arrives on a WMI thread. Queued rather than invoked synchronously so the WMI thread
            // is never blocked on the UI, and so events are handled in the order they came.
            var dispatcher = Application.Current?.Dispatcher;

            if (dispatcher == null || dispatcher.HasShutdownStarted)
            {
                return;
            }

            dispatcher.InvokeAsync(() =>
            {
                if (HasInitialized
                    && DefaultBrightnessController is BuiltInDisplayBrightnessController builtIn
                    && BrightnessControllers.Contains(builtIn))
                {
                    // Ignored when it is only the echo of our own write; otherwise the controller
                    // takes the new level without writing it, and Controller_PropertyChanged moves
                    // the slider and the other displays to match.
                    builtIn.ReportBrightness(e.NewValue);
                }
            });
        }
    }
}
