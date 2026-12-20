using System.Windows;
using System.Windows.Controls;

namespace Aurelia.Controls
{
    /// <summary>
    /// A titled run of settings cards. Cards placed inside it are stacked with the small gap the
    /// Windows 11 Settings app uses, and groups are spaced well apart from each other.
    /// </summary>
    public class SettingsGroup : ItemsControl
    {
        static SettingsGroup()
        {
            DefaultStyleKeyProperty.OverrideMetadata(typeof(SettingsGroup), new FrameworkPropertyMetadata(typeof(SettingsGroup)));
        }

        public static readonly DependencyProperty HeaderProperty = DependencyProperty.Register(
            nameof(Header), typeof(object), typeof(SettingsGroup), new PropertyMetadata(null));

        public object Header
        {
            get => GetValue(HeaderProperty);
            set => SetValue(HeaderProperty, value);
        }

        public static readonly DependencyProperty DescriptionProperty = DependencyProperty.Register(
            nameof(Description), typeof(object), typeof(SettingsGroup), new PropertyMetadata(null));

        /// <summary>Optional line under the group header.</summary>
        public object Description
        {
            get => GetValue(DescriptionProperty);
            set => SetValue(DescriptionProperty, value);
        }

        protected override System.Windows.Automation.Peers.AutomationPeer OnCreateAutomationPeer() =>
            new SettingsGroupAutomationPeer(this);

        // Cards are added straight into the group, so each one is its own container.
        protected override bool IsItemItsOwnContainerOverride(object item) => item is UIElement;
    }
}
