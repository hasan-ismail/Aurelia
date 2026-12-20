using System.Windows;
using System.Windows.Controls;

namespace Aurelia.Controls
{
    /// <summary>A single keyboard key drawn as a little raised key cap, e.g. "Ctrl".</summary>
    public class KeyCap : ContentControl
    {
        static KeyCap()
        {
            DefaultStyleKeyProperty.OverrideMetadata(typeof(KeyCap), new FrameworkPropertyMetadata(typeof(KeyCap)));
            FocusableProperty.OverrideMetadata(typeof(KeyCap), new FrameworkPropertyMetadata(false));
            IsTabStopProperty.OverrideMetadata(typeof(KeyCap), new FrameworkPropertyMetadata(false));
        }

        public static readonly DependencyProperty IsAccentProperty = DependencyProperty.Register(
            nameof(IsAccent), typeof(bool), typeof(KeyCap), new PropertyMetadata(false));

        /// <summary>Draws the cap in the accent colour, e.g. for keys being recorded.</summary>
        public bool IsAccent
        {
            get => (bool)GetValue(IsAccentProperty);
            set => SetValue(IsAccentProperty, value);
        }
    }
}
