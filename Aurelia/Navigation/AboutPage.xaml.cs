using System.Diagnostics;
using System.Windows;
using System.Windows.Controls;

namespace Aurelia.Navigation
{
    public partial class AboutPage : Page
    {
        public AboutPage()
        {
            InitializeComponent();
        }

        /// <summary>Opens a link card's address in the default browser.</summary>
        private void Link_Click(object sender, RoutedEventArgs e)
        {
            if (sender is FrameworkElement { Tag: string url })
            {
                try
                {
                    Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
                }
                catch
                {
                    // No browser registered: nothing useful to do.
                }
            }
        }
    }
}
