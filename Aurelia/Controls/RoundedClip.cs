using System.Windows;
using System.Windows.Media;

namespace Aurelia.Controls
{
    /// <summary>
    /// Clips an element to a rounded rectangle that follows its size, so layered backgrounds
    /// (gradients, the jellyfish layer) get the same rounded corners as the card around them.
    /// </summary>
    public static class RoundedClip
    {
        public static readonly DependencyProperty RadiusProperty = DependencyProperty.RegisterAttached(
            "Radius", typeof(double), typeof(RoundedClip), new PropertyMetadata(0.0, OnRadiusChanged));

        public static double GetRadius(DependencyObject d) => (double)d.GetValue(RadiusProperty);

        public static void SetRadius(DependencyObject d, double value) => d.SetValue(RadiusProperty, value);

        private static void OnRadiusChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
        {
            if (d is not FrameworkElement element)
            {
                return;
            }

            element.SizeChanged -= OnSizeChanged;

            if ((double)e.NewValue > 0)
            {
                element.SizeChanged += OnSizeChanged;
                Update(element);
            }
            else
            {
                element.ClearValue(UIElement.ClipProperty);
            }
        }

        private static void OnSizeChanged(object sender, SizeChangedEventArgs e) => Update((FrameworkElement)sender);

        private static void Update(FrameworkElement element)
        {
            double r = GetRadius(element);
            var geometry = new RectangleGeometry(new Rect(0, 0, element.ActualWidth, element.ActualHeight), r, r);
            geometry.Freeze();
            element.Clip = geometry;
        }
    }
}
