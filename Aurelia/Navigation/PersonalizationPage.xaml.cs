using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using Aurelia.UI;

namespace Aurelia.Navigation
{
    public partial class PersonalizationPage : Page
    {
        public PersonalizationPage()
        {
            InitializeComponent();
        }

        private void ThemePresetButton_Click(object sender, RoutedEventArgs e)
        {
            if (sender is ButtonBase { Tag: FlyoutThemePreset preset })
            {
                FlyoutHandler.Instance?.UIManager?.ApplyThemePreset(preset);
            }
        }
    }
}
