using System.Windows;
using System.Windows.Controls;

namespace Aurelia.Navigation
{
    public partial class GeneralSettingsPage : Page
    {
        public GeneralSettingsPage()
        {
            InitializeComponent();
        }

        // The tiles' bodies lead to the feature's own settings; their switches only toggle.
        private void FlyoutsTile_Click(object sender, RoutedEventArgs e) => Navigate("audio_module");

        private void VoiceTile_Click(object sender, RoutedEventArgs e) => Navigate("voice_typing");

        private void Navigate(string tag) => (Window.GetWindow(this) as SettingsWindow)?.NavigateTo(tag);
    }
}
