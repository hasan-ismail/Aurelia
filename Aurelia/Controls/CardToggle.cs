using System.Windows;
using System.Windows.Controls;

namespace Aurelia.Controls
{
    /// <summary>
    /// A toggle switch laid out for the right edge of a settings card: the "On"/"Off" label sits to
    /// the left of the switch, so the switch itself lines up flush with the other cards' controls
    /// and does not shift sideways when the label changes length.
    /// </summary>
    public class CardToggle : Control
    {
        static CardToggle()
        {
            DefaultStyleKeyProperty.OverrideMetadata(typeof(CardToggle), new FrameworkPropertyMetadata(typeof(CardToggle)));
            FocusableProperty.OverrideMetadata(typeof(CardToggle), new FrameworkPropertyMetadata(false));
            IsTabStopProperty.OverrideMetadata(typeof(CardToggle), new FrameworkPropertyMetadata(false));
        }

        public static readonly DependencyProperty IsOnProperty = DependencyProperty.Register(
            nameof(IsOn), typeof(bool), typeof(CardToggle),
            new FrameworkPropertyMetadata(false, FrameworkPropertyMetadataOptions.BindsTwoWayByDefault));

        public bool IsOn
        {
            get => (bool)GetValue(IsOnProperty);
            set => SetValue(IsOnProperty, value);
        }

        public static readonly DependencyProperty OnContentProperty = DependencyProperty.Register(
            nameof(OnContent), typeof(string), typeof(CardToggle), new PropertyMetadata(Properties.Strings.Settings_On));

        public string OnContent
        {
            get => (string)GetValue(OnContentProperty);
            set => SetValue(OnContentProperty, value);
        }

        public static readonly DependencyProperty OffContentProperty = DependencyProperty.Register(
            nameof(OffContent), typeof(string), typeof(CardToggle), new PropertyMetadata(Properties.Strings.Settings_Off));

        public string OffContent
        {
            get => (string)GetValue(OffContentProperty);
            set => SetValue(OffContentProperty, value);
        }
    }
}
