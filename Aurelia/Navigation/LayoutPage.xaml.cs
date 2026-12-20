using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace Aurelia.Navigation
{
    public partial class LayoutPage : Page
    {
        public LayoutPage()
        {
            InitializeComponent();
        }

        /// <summary>
        /// The alignment picker draws its own "Flyout alignment" title, which the card around it
        /// already shows as its header, so the inner one is hidden here.
        /// </summary>
        private void AlignmentPicker_Loaded(object sender, RoutedEventArgs e)
        {
            if (sender is DependencyObject picker && FindTitle(picker) is TextBlock title)
            {
                title.Visibility = Visibility.Collapsed;
            }
        }

        private static TextBlock FindTitle(DependencyObject parent)
        {
            for (int i = 0; i < VisualTreeHelper.GetChildrenCount(parent); i++)
            {
                DependencyObject child = VisualTreeHelper.GetChild(parent, i);

                if (child is TextBlock { Text: var text } block && text == Properties.Strings.Settings_FlyoutAlignment)
                {
                    return block;
                }

                if (FindTitle(child) is TextBlock found)
                {
                    return found;
                }
            }

            return null;
        }
    }
}
