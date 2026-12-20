using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Animation;

namespace Aurelia.Controls
{
    public enum StatusKind
    {
        Neutral,
        Success,
        Busy,
        Warning,
        Error
    }

    /// <summary>
    /// A small coloured dot for a live state. <see cref="StatusKind.Busy"/> pulses a soft ring
    /// around it, unless Windows' "Show animations" setting is off.
    /// </summary>
    [TemplatePart(Name = PartHalo, Type = typeof(UIElement))]
    public class StatusDot : Control
    {
        private const string PartHalo = "PART_Halo";

        private UIElement halo;
        private readonly ScaleTransform haloScale = new(1, 1);

        static StatusDot()
        {
            DefaultStyleKeyProperty.OverrideMetadata(typeof(StatusDot), new FrameworkPropertyMetadata(typeof(StatusDot)));
            FocusableProperty.OverrideMetadata(typeof(StatusDot), new FrameworkPropertyMetadata(false));
        }

        public StatusDot()
        {
            IsVisibleChanged += (_, _) => UpdatePulse();
        }

        public static readonly DependencyProperty StatusProperty = DependencyProperty.Register(
            nameof(Status), typeof(StatusKind), typeof(StatusDot),
            new PropertyMetadata(StatusKind.Neutral, (d, _) => ((StatusDot)d).UpdatePulse()));

        public StatusKind Status
        {
            get => (StatusKind)GetValue(StatusProperty);
            set => SetValue(StatusProperty, value);
        }

        public override void OnApplyTemplate()
        {
            base.OnApplyTemplate();

            halo = GetTemplateChild(PartHalo) as UIElement;

            if (halo != null)
            {
                halo.RenderTransformOrigin = new Point(0.5, 0.5);
                halo.RenderTransform = haloScale;
            }

            UpdatePulse();
        }

        private void UpdatePulse()
        {
            if (halo == null)
            {
                return;
            }

            bool pulse = Status == StatusKind.Busy && IsVisible && SystemParameters.ClientAreaAnimation;

            if (!pulse)
            {
                halo.BeginAnimation(OpacityProperty, null);
                haloScale.BeginAnimation(ScaleTransform.ScaleXProperty, null);
                haloScale.BeginAnimation(ScaleTransform.ScaleYProperty, null);
                halo.Opacity = 0;
                return;
            }

            var duration = new Duration(TimeSpan.FromSeconds(1.5));
            var grow = new DoubleAnimation(1, 2.6, duration)
            {
                RepeatBehavior = RepeatBehavior.Forever,
                EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
            };
            var fade = new DoubleAnimation(0.55, 0, duration) { RepeatBehavior = RepeatBehavior.Forever };

            haloScale.BeginAnimation(ScaleTransform.ScaleXProperty, grow);
            haloScale.BeginAnimation(ScaleTransform.ScaleYProperty, grow);
            halo.BeginAnimation(OpacityProperty, fade);
        }
    }
}
