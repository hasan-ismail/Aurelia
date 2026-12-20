using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Windows;
using System.Windows.Data;
using System.Windows.Media;
using ModernWpf;

namespace Aurelia.Converters
{
    /// <summary>
    /// True when the value's text equals the parameter. Converting back returns the parameter
    /// (parsed into an enum if the target is one) for true, and leaves the source alone for false,
    /// which is what a group of radio buttons over one string or enum needs.
    /// </summary>
    public class EqualsConverter : IValueConverter
    {
        public object Convert(object value, Type targetType, object parameter, CultureInfo culture) =>
            string.Equals(value?.ToString() ?? string.Empty, parameter?.ToString() ?? string.Empty, StringComparison.OrdinalIgnoreCase);

        public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture)
        {
            if (value is not true)
            {
                return Binding.DoNothing;
            }

            if (targetType.IsEnum && parameter is string text)
            {
                return Enum.Parse(targetType, text, ignoreCase: true);
            }

            return parameter;
        }
    }

    /// <summary>Visible when the value's text equals the parameter (or differs, with <see cref="Invert"/>).</summary>
    public class EqualsToVisibilityConverter : IValueConverter
    {
        public bool Invert { get; set; }

        public object Convert(object value, Type targetType, object parameter, CultureInfo culture)
        {
            bool equal = (parameter?.ToString() ?? string.Empty)
                .Split('|')
                .Any(p => string.Equals(value?.ToString() ?? string.Empty, p, StringComparison.OrdinalIgnoreCase));

            return equal != Invert ? Visibility.Visible : Visibility.Collapsed;
        }

        public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>True when every bound value has the same text.</summary>
    public class MultiEqualsConverter : IMultiValueConverter
    {
        public object Convert(object[] values, Type targetType, object parameter, CultureInfo culture)
        {
            if (values == null || values.Length < 2)
            {
                return false;
            }

            string first = values[0]?.ToString() ?? string.Empty;
            return values.Skip(1).All(v => string.Equals(first, v?.ToString() ?? string.Empty, StringComparison.Ordinal));
        }

        public object[] ConvertBack(object value, Type[] targetTypes, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>Visible only when every bound boolean is false (or true, with <see cref="AllTrue"/>).</summary>
    public class AllBooleansToVisibilityConverter : IMultiValueConverter
    {
        public bool AllTrue { get; set; }

        public object Convert(object[] values, Type targetType, object parameter, CultureInfo culture) =>
            values != null && values.All(v => v is bool b && b == AllTrue) ? Visibility.Visible : Visibility.Collapsed;

        public object[] ConvertBack(object value, Type[] targetTypes, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>Collapsed for null or empty text (visible for it, with <see cref="Invert"/>).</summary>
    public class NullOrEmptyToVisibilityConverter : IValueConverter
    {
        public bool Invert { get; set; }

        public object Convert(object value, Type targetType, object parameter, CultureInfo culture)
        {
            bool empty = value == null || (value is string s && string.IsNullOrWhiteSpace(s));
            return empty == Invert ? Visibility.Visible : Visibility.Collapsed;
        }

        public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>Picks <see cref="TrueValue"/> or <see cref="FalseValue"/>.</summary>
    public class BoolToObjectConverter : IValueConverter
    {
        public object TrueValue { get; set; }

        public object FalseValue { get; set; }

        public object Convert(object value, Type targetType, object parameter, CultureInfo culture) =>
            value is true ? TrueValue : FalseValue;

        public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) =>
            Equals(value, TrueValue);
    }

    /// <summary>
    /// Looks up a localized string named <see cref="Prefix"/> + the value, e.g. "General.FlyoutKey."
    /// + "Aurelia". Falls back to the value's own text.
    /// </summary>
    public class ResourceStringConverter : IValueConverter
    {
        public string Prefix { get; set; } = string.Empty;

        public object Convert(object value, Type targetType, object parameter, CultureInfo culture)
        {
            string name = value?.ToString() ?? string.Empty;
            return Properties.Strings.ResourceManager.GetString(Prefix + name, Properties.Strings.Culture) ?? name;
        }

        public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>
    /// Formats the value with a localized pattern held in the parameter, e.g. "{0} ms".
    /// </summary>
    public class StringFormatConverter : IValueConverter
    {
        public object Convert(object value, Type targetType, object parameter, CultureInfo culture) =>
            string.Format(CultureInfo.CurrentCulture, parameter?.ToString() ?? "{0}", value);

        public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>
    /// Maps null to "" for display and "" back to null, so "System default" can be a real entry in a
    /// picker whose source property uses null for it. A null pushed back by a picker that is merely
    /// rebuilding its items is ignored.
    /// </summary>
    public class NullToEmptyStringConverter : IValueConverter
    {
        public object Convert(object value, Type targetType, object parameter, CultureInfo culture) =>
            value ?? string.Empty;

        public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) => value switch
        {
            null => Binding.DoNothing,
            string { Length: 0 } => null,
            _ => value
        };
    }

    /// <summary>Passes values through but never writes null back to the source.</summary>
    public class IgnoreNullConverter : IValueConverter
    {
        public object Convert(object value, Type targetType, object parameter, CultureInfo culture) => value;

        public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) =>
            value ?? Binding.DoNothing;
    }

    /// <summary>"ctrl+alt+v" → ["Ctrl", "Alt", "V"], for drawing a shortcut as key caps.</summary>
    public class HotkeyLabelsConverter : IValueConverter
    {
        public object Convert(object value, Type targetType, object parameter, CultureInfo culture) =>
            Controls.HotkeyText.ToLabels(value as string);

        public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>An entry of a picker that shows one thing and stores another.</summary>
    public sealed record SelectableOption(string Value, string Display)
    {
        public override string ToString() => Display;
    }

    /// <summary>
    /// Builds a picker list from a string collection, with a "System default" entry (value "") in
    /// front. Bind the collection and its Count so the list rebuilds when the collection changes.
    /// </summary>
    public class DefaultFirstOptionsConverter : IMultiValueConverter
    {
        public string DefaultText { get; set; } = Properties.Strings.Settings_SystemDefault;

        public object Convert(object[] values, Type targetType, object parameter, CultureInfo culture)
        {
            var list = new List<SelectableOption> { new(string.Empty, DefaultText) };

            if (values?.Length > 0 && values[0] is IEnumerable items)
            {
                list.AddRange(items.OfType<string>().Where(s => !string.IsNullOrEmpty(s)).Distinct().Select(s => new SelectableOption(s, s)));
            }

            return list;
        }

        public object[] ConvertBack(object value, Type[] targetTypes, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>
    /// Copies a string collection and makes sure the current selection (the last value) is in it,
    /// so a picker can show the configured choice before the full list has arrived.
    /// </summary>
    public class EnsureSelectionInListConverter : IMultiValueConverter
    {
        public object Convert(object[] values, Type targetType, object parameter, CultureInfo culture)
        {
            var list = new List<string>();

            if (values?.Length > 0 && values[0] is IEnumerable items)
            {
                list.AddRange(items.OfType<string>().Where(s => !string.IsNullOrEmpty(s)));
            }

            if (values?.Length > 1 && values[^1] is string selected && !string.IsNullOrEmpty(selected) && !list.Contains(selected))
            {
                list.Insert(0, selected);
            }

            return list.Distinct().ToList();
        }

        public object[] ConvertBack(object value, Type[] targetTypes, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }

    /// <summary>
    /// Values for the miniature flyout drawn on each theme preset tile. The parameter picks what:
    /// "Background" and "Card" take the preset's <see cref="ElementTheme"/>; "Radius" scales its
    /// corner radius down to the miniature; "Opacity" turns its percentage into 0–1.
    /// </summary>
    public class PresetPreviewConverter : IValueConverter
    {
        private static readonly Brush DarkBackground = Frozen(new LinearGradientBrush(
            Color.FromRgb(0x2A, 0x2D, 0x36), Color.FromRgb(0x16, 0x17, 0x1C), 60));

        private static readonly Brush LightBackground = Frozen(new LinearGradientBrush(
            Color.FromRgb(0xF7, 0xF8, 0xFB), Color.FromRgb(0xDC, 0xE0, 0xE8), 60));

        private static readonly Brush SystemBackground = Frozen(new LinearGradientBrush(
            new GradientStopCollection
            {
                new(Color.FromRgb(0xEE, 0xF0, 0xF4), 0),
                new(Color.FromRgb(0xEE, 0xF0, 0xF4), 0.5),
                new(Color.FromRgb(0x20, 0x22, 0x29), 0.5),
                new(Color.FromRgb(0x20, 0x22, 0x29), 1),
            }, new Point(0, 0), new Point(1, 1)));

        private static readonly Brush DarkCard = Frozen(new SolidColorBrush(Color.FromRgb(0x2C, 0x2C, 0x31)));
        private static readonly Brush LightCard = Frozen(new SolidColorBrush(Color.FromRgb(0xFF, 0xFF, 0xFF)));
        private static readonly Brush SystemCard = Frozen(new LinearGradientBrush(
            new GradientStopCollection
            {
                new(Color.FromRgb(0xFF, 0xFF, 0xFF), 0),
                new(Color.FromRgb(0xFF, 0xFF, 0xFF), 0.5),
                new(Color.FromRgb(0x2C, 0x2C, 0x31), 0.5),
                new(Color.FromRgb(0x2C, 0x2C, 0x31), 1),
            }, new Point(0, 0), new Point(1, 1)));

        private static Brush Frozen(Brush b)
        {
            b.Freeze();
            return b;
        }

        public object Convert(object value, Type targetType, object parameter, CultureInfo culture)
        {
            switch (parameter as string)
            {
                case "Background":
                    return value switch
                    {
                        ElementTheme.Dark => DarkBackground,
                        ElementTheme.Light => LightBackground,
                        _ => SystemBackground
                    };
                case "Card":
                    return value switch
                    {
                        ElementTheme.Dark => DarkCard,
                        ElementTheme.Light => LightCard,
                        _ => SystemCard
                    };
                case "Radius":
                    return new CornerRadius(value is double r ? Math.Max(1, r * 0.42) : 4);
                case "Opacity":
                    // Kept readable on the tiny tile even for the most see-through presets.
                    return value is double o ? Math.Clamp(o / 100.0, 0.55, 1) : 1.0;
                default:
                    return DependencyProperty.UnsetValue;
            }
        }

        public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) =>
            throw new NotSupportedException();
    }
}
