using Microsoft.Win32;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;

namespace Aurelia.Workarounds
{
    /// <summary>
    /// Temporary workaround for WM_PAINT Storm issue - #12
    /// </summary>
    internal class RenderLoopFix
    {
        public static void Initialize()
        {
            SystemEvents.SessionSwitch += SystemEvents_SessionSwitch;
            SystemEvents.PowerModeChanged += SystemEvents_PowerModeChanged;
        }

        private static void SystemEvents_SessionSwitch(object sender, SessionSwitchEventArgs e)
        {
            ApplyFix();
        }

        private static void SystemEvents_PowerModeChanged(object sender, PowerModeChangedEventArgs e)
        {
            ApplyFix();
        }

        /// <summary>Set when a fix was skipped because Aurelia's flyouts were off.</summary>
        private static bool fixSkipped;

        public static void ApplyFix()
        {
            if (FlyoutHandler.HasInitialized)
            {
                // With the flyouts off (WindowsDefault) or hiding everything (None), Aurelia never
                // shows its flyout window, so don't flash it now. Catch up when they're turned on.
                if (FlyoutHandler.Instance.DefaultFlyout != DefaultFlyout.Aurelia)
                {
                    fixSkipped = true;
                    return;
                }

                fixSkipped = false;

                var flyoutWindow = FlyoutHandler.Instance.OnScreenFlyoutWindow;
                flyoutWindow?.Show();

                Task.Run(() =>
                {
                    Thread.Sleep(1000);
                    Application.Current.Dispatcher.Invoke(() =>
                    {
                        if (flyoutWindow != null && !flyoutWindow.IsOpen)
                        {
                            flyoutWindow?.Hide();
                        }
                    });
                });
            }
        }

        /// <summary>Applies a fix that was skipped while the flyouts were off, if there was one.</summary>
        public static void ApplySkippedFix()
        {
            if (fixSkipped)
            {
                ApplyFix();
            }
        }

        ~RenderLoopFix()
        {
            SystemEvents.SessionSwitch -= SystemEvents_SessionSwitch;
            SystemEvents.PowerModeChanged -= SystemEvents_PowerModeChanged;
        }
    }
}
