using System.Windows.Controls;
using System.Windows.Input;
using Aurelia.Core.Display;

namespace Aurelia.Controls
{
    public partial class BrightnessControl : UserControl
    {
        public BrightnessControl()
        {
            InitializeComponent();
        }

        /// <summary>
        /// One step of brightness per notch of the mouse wheel, like the volume slider.
        /// </summary>
        private void BrightnessSlider_PreviewMouseWheel(object sender, MouseWheelEventArgs e)
        {
            if (BrightnessManager.Instance is not BrightnessManager manager || !manager.HasBrightnessControllers)
            {
                return;
            }

            manager.Brightness = System.Math.Round(manager.Brightness + (e.Delta / 120.0));
            e.Handled = true;
        }
    }
}
