using System;
using System.Collections.Generic;
using System.Globalization;
using System.Windows.Data;
using Aurelia.Controls;
using Aurelia.Properties;
using Aurelia.Voice;

namespace Aurelia.Converters
{
    /// <summary>
    /// Shared mapping from the voice service's raw state to what the settings window says about it.
    /// </summary>
    internal static class VoiceStatus
    {
        /// <summary>Reads the bindings shared by the voice converters: IsEnabled, HostState, ModelState, IsDictating.</summary>
        public static (bool enabled, VoiceHostState host, VoiceModelState model, bool dictating) Read(object[] values)
        {
            bool enabled = values.Length > 0 && values[0] is true;
            VoiceHostState host = values.Length > 1 && values[1] is VoiceHostState h ? h : VoiceHostState.Off;
            VoiceModelState model = values.Length > 2 && values[2] is VoiceModelState m ? m : VoiceModelState.Unloaded;
            bool dictating = values.Length > 3 && values[3] is true;
            return (enabled, host, model, dictating);
        }

        public static StatusKind Kind(bool enabled, VoiceHostState host, VoiceModelState model, bool dictating)
        {
            if (!enabled)
            {
                return StatusKind.Neutral;
            }

            return host switch
            {
                VoiceHostState.NotInstalled => StatusKind.Warning,
                VoiceHostState.Starting => StatusKind.Busy,
                VoiceHostState.Restarting => StatusKind.Warning,
                VoiceHostState.Failed => StatusKind.Error,
                VoiceHostState.Running => model switch
                {
                    VoiceModelState.Ready => dictating ? StatusKind.Busy : StatusKind.Success,
                    VoiceModelState.Loading => StatusKind.Busy,
                    _ => StatusKind.Neutral
                },
                // Switched on but the host hasn't reported in yet: same as starting.
                _ => StatusKind.Busy
            };
        }

        public static string Text(bool enabled, VoiceHostState host, VoiceModelState model, bool dictating)
        {
            if (!enabled)
            {
                return Strings.Voice_Status_Off;
            }

            return host switch
            {
                VoiceHostState.NotInstalled => Strings.Voice_Status_NotInstalled,
                VoiceHostState.Starting => Strings.Voice_Status_Starting,
                VoiceHostState.Restarting => Strings.Voice_Status_Restarting,
                VoiceHostState.Failed => Strings.Voice_Status_Failed,
                VoiceHostState.Running => model switch
                {
                    VoiceModelState.Ready => dictating ? Strings.Voice_Status_Listening : Strings.Voice_Status_Ready,
                    VoiceModelState.Loading => Strings.Voice_Status_Loading,
                    _ => Strings.Voice_Status_Unloaded
                },
                // Switched on but the host hasn't reported in yet.
                _ => Strings.Voice_Status_Starting
            };
        }
    }

    /// <summary>[IsEnabled, HostState, ModelState, IsDictating] → the status line on the Voice typing page.</summary>
    public class VoiceStatusTextConverter : IMultiValueConverter
    {
        public object Convert(object[] values, Type targetType, object parameter, CultureInfo culture)
        {
            var (enabled, host, model, dictating) = VoiceStatus.Read(values);
            return VoiceStatus.Text(enabled, host, model, dictating);
        }

        public object[] ConvertBack(object value, Type[] targetTypes, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>[IsEnabled, HostState, ModelState, IsDictating] → the colour of the status dot.</summary>
    public class VoiceStatusKindConverter : IMultiValueConverter
    {
        public object Convert(object[] values, Type targetType, object parameter, CultureInfo culture)
        {
            var (enabled, host, model, dictating) = VoiceStatus.Read(values);
            return VoiceStatus.Kind(enabled, host, model, dictating);
        }

        public object[] ConvertBack(object value, Type[] targetTypes, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>
    /// [IsEnabled, HostState, ModelState, IsDictating, Device, HotkeyDisplay] → the one-line summary
    /// on the General page's Voice typing tile, e.g. "Ready on NPU · Ctrl + Alt + V".
    /// </summary>
    public class VoiceTileStatusConverter : IMultiValueConverter
    {
        public object Convert(object[] values, Type targetType, object parameter, CultureInfo culture)
        {
            var (enabled, host, model, dictating) = VoiceStatus.Read(values);
            string device = values.Length > 4 ? values[4] as string : null;
            string hotkey = values.Length > 5 ? values[5] as string : null;

            if (!enabled)
            {
                return Strings.Voice_Tile_Off;
            }

            if (host == VoiceHostState.Running && !dictating)
            {
                if (model == VoiceModelState.Ready)
                {
                    return string.Format(culture, Strings.Voice_Tile_ReadyFormat, device ?? "NPU", hotkey ?? string.Empty);
                }

                if (model == VoiceModelState.Unloaded)
                {
                    return string.Format(culture, Strings.Voice_Tile_UnloadedFormat, hotkey ?? string.Empty);
                }
            }

            return VoiceStatus.Text(enabled, host, model, dictating);
        }

        public object[] ConvertBack(object value, Type[] targetTypes, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>[ModelName, Device, LatencyMs] → "whisper-base-int8 · NPU · ~120 ms per pass".</summary>
    public class VoiceDetailTextConverter : IMultiValueConverter
    {
        public object Convert(object[] values, Type targetType, object parameter, CultureInfo culture)
        {
            var parts = new List<string>(3);

            if (values.Length > 0 && values[0] is string model && model.Length > 0)
            {
                parts.Add(model);
            }

            if (values.Length > 1 && values[1] is string device && device.Length > 0)
            {
                parts.Add(device);
            }

            if (values.Length > 2 && values[2] is double latency && latency > 0)
            {
                parts.Add(string.Format(culture, Strings.Voice_LatencyFormat, Math.Round(latency)));
            }

            return string.Join(" · ", parts);
        }

        public object[] ConvertBack(object value, Type[] targetTypes, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }
}
