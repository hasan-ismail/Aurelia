using System.Windows;
using System.Windows.Controls;

namespace Aurelia.Controls
{
    /// <summary>"Flyouts are off" notice with a button that turns them back on.</summary>
    public partial class FlyoutsOffBanner : UserControl
    {
        public FlyoutsOffBanner()
        {
            InitializeComponent();
        }

        private void TurnOn_Click(object sender, RoutedEventArgs e)
        {
            if (FlyoutHandler.Instance != null)
            {
                FlyoutHandler.Instance.FlyoutsEnabled = true;
            }
        }
    }
}
