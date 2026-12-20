using System.Windows;
using System.Windows.Controls;

namespace Aurelia.Controls
{
    public enum InfoBannerSeverity
    {
        Informational,
        Success,
        Warning,
        Error
    }

    /// <summary>
    /// A coloured message strip in the style of the WinUI InfoBar: an icon, a title, a message and
    /// an optional action (its content), used for "flyouts are off", setup and error notices.
    /// </summary>
    public class InfoBanner : ContentControl
    {
        static InfoBanner()
        {
            DefaultStyleKeyProperty.OverrideMetadata(typeof(InfoBanner), new FrameworkPropertyMetadata(typeof(InfoBanner)));
        }

        public static readonly DependencyProperty SeverityProperty = DependencyProperty.Register(
            nameof(Severity), typeof(InfoBannerSeverity), typeof(InfoBanner),
            new PropertyMetadata(InfoBannerSeverity.Informational));

        public InfoBannerSeverity Severity
        {
            get => (InfoBannerSeverity)GetValue(SeverityProperty);
            set => SetValue(SeverityProperty, value);
        }

        public static readonly DependencyProperty TitleProperty = DependencyProperty.Register(
            nameof(Title), typeof(string), typeof(InfoBanner), new PropertyMetadata(null));

        public string Title
        {
            get => (string)GetValue(TitleProperty);
            set => SetValue(TitleProperty, value);
        }

        public static readonly DependencyProperty MessageProperty = DependencyProperty.Register(
            nameof(Message), typeof(string), typeof(InfoBanner), new PropertyMetadata(null));

        public string Message
        {
            get => (string)GetValue(MessageProperty);
            set => SetValue(MessageProperty, value);
        }

        public static readonly DependencyProperty IconProperty = DependencyProperty.Register(
            nameof(Icon), typeof(string), typeof(InfoBanner), new PropertyMetadata(null));

        /// <summary>Overrides the severity's own glyph.</summary>
        public string Icon
        {
            get => (string)GetValue(IconProperty);
            set => SetValue(IconProperty, value);
        }
    }
}
