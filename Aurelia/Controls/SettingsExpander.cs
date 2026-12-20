using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Animation;

namespace Aurelia.Controls
{
    /// <summary>
    /// A settings card that folds open to reveal related settings underneath it.
    /// </summary>
    /// <remarks>
    /// Its content is usually a panel of <see cref="SettingsCard"/>s. Those pick up the flat,
    /// divided "nested" look automatically, so the page markup stays the same as for top-level cards.
    /// </remarks>
    [TemplatePart(Name = PartHeader, Type = typeof(FrameworkElement))]
    [TemplatePart(Name = PartHeaderContent, Type = typeof(ContentPresenter))]
    [TemplatePart(Name = PartChevron, Type = typeof(UIElement))]
    [TemplatePart(Name = PartHoverOverlay, Type = typeof(UIElement))]
    public class SettingsExpander : ContentControl
    {
        private const string PartHeader = "PART_Header";
        private const string PartHeaderContent = "PART_HeaderContent";
        private const string PartChevron = "PART_Chevron";
        private const string PartHoverOverlay = "PART_HoverOverlay";

        private FrameworkElement header;
        private ContentPresenter headerContent;
        private UIElement chevron;
        private UIElement hoverOverlay;
        private readonly RotateTransform chevronRotation = new();
        private bool pressed;

        static SettingsExpander()
        {
            DefaultStyleKeyProperty.OverrideMetadata(typeof(SettingsExpander), new FrameworkPropertyMetadata(typeof(SettingsExpander)));
        }

        protected override void OnInitialized(EventArgs e)
        {
            base.OnInitialized(e);

            if (TryFindResource("SettingsNestedCardStyle") is Style nested && !Resources.Contains(typeof(SettingsCard)))
            {
                Resources[typeof(SettingsCard)] = nested;
            }
        }

        public static readonly DependencyProperty HeaderProperty = DependencyProperty.Register(
            nameof(Header), typeof(object), typeof(SettingsExpander), new PropertyMetadata(null));

        public object Header
        {
            get => GetValue(HeaderProperty);
            set => SetValue(HeaderProperty, value);
        }

        public static readonly DependencyProperty DescriptionProperty = DependencyProperty.Register(
            nameof(Description), typeof(object), typeof(SettingsExpander), new PropertyMetadata(null));

        public object Description
        {
            get => GetValue(DescriptionProperty);
            set => SetValue(DescriptionProperty, value);
        }

        public static readonly DependencyProperty IconProperty = DependencyProperty.Register(
            nameof(Icon), typeof(string), typeof(SettingsExpander), new PropertyMetadata(null));

        public string Icon
        {
            get => (string)GetValue(IconProperty);
            set => SetValue(IconProperty, value);
        }

        public static readonly DependencyProperty HeaderContentProperty = DependencyProperty.Register(
            nameof(HeaderContent), typeof(object), typeof(SettingsExpander), new PropertyMetadata(null));

        /// <summary>A control shown in the header row, left of the chevron.</summary>
        public object HeaderContent
        {
            get => GetValue(HeaderContentProperty);
            set => SetValue(HeaderContentProperty, value);
        }

        public static readonly DependencyProperty IsExpandedProperty = DependencyProperty.Register(
            nameof(IsExpanded), typeof(bool), typeof(SettingsExpander),
            new FrameworkPropertyMetadata(false, FrameworkPropertyMetadataOptions.BindsTwoWayByDefault,
                (d, _) => ((SettingsExpander)d).UpdateChevron(true)));

        public bool IsExpanded
        {
            get => (bool)GetValue(IsExpandedProperty);
            set => SetValue(IsExpandedProperty, value);
        }

        protected override System.Windows.Automation.Peers.AutomationPeer OnCreateAutomationPeer() =>
            new SettingsExpanderAutomationPeer(this);

        public override void OnApplyTemplate()
        {
            if (header != null)
            {
                header.MouseLeftButtonDown -= OnHeaderMouseDown;
                header.MouseLeftButtonUp -= OnHeaderMouseUp;
                header.MouseEnter -= OnHeaderMouseEnter;
                header.MouseLeave -= OnHeaderMouseLeave;
                header.KeyDown -= OnHeaderKeyDown;
            }

            base.OnApplyTemplate();

            header = GetTemplateChild(PartHeader) as FrameworkElement;
            headerContent = GetTemplateChild(PartHeaderContent) as ContentPresenter;
            chevron = GetTemplateChild(PartChevron) as UIElement;
            hoverOverlay = GetTemplateChild(PartHoverOverlay) as UIElement;

            if (chevron != null)
            {
                chevron.RenderTransformOrigin = new Point(0.5, 0.5);
                chevron.RenderTransform = chevronRotation;
            }

            if (hoverOverlay != null)
            {
                hoverOverlay.Opacity = 0;
            }

            if (header != null)
            {
                header.MouseLeftButtonDown += OnHeaderMouseDown;
                header.MouseLeftButtonUp += OnHeaderMouseUp;
                header.MouseEnter += OnHeaderMouseEnter;
                header.MouseLeave += OnHeaderMouseLeave;
                header.KeyDown += OnHeaderKeyDown;
            }

            UpdateChevron(false);
        }

        private void UpdateChevron(bool animate)
        {
            double angle = IsExpanded ? 180 : 0;

            if (animate && SettingsCard.AnimationsEnabled)
            {
                chevronRotation.BeginAnimation(RotateTransform.AngleProperty,
                    new DoubleAnimation(angle, TimeSpan.FromMilliseconds(180))
                    {
                        EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
                    });
            }
            else
            {
                chevronRotation.BeginAnimation(RotateTransform.AngleProperty, null);
                chevronRotation.Angle = angle;
            }
        }

        private bool IsFromHeaderContent(object source)
        {
            if (headerContent == null || source is not DependencyObject node)
            {
                return false;
            }

            while (node != null && node != header)
            {
                if (node == headerContent)
                {
                    return true;
                }

                node = node is Visual ? VisualTreeHelper.GetParent(node) : LogicalTreeHelper.GetParent(node);
            }

            return false;
        }

        private void OnHeaderMouseDown(object sender, MouseButtonEventArgs e)
        {
            if (e.Handled || IsFromHeaderContent(e.OriginalSource))
            {
                return;
            }

            pressed = true;
            header.Focus();
            header.CaptureMouse();
            e.Handled = true;
        }

        private void OnHeaderMouseUp(object sender, MouseButtonEventArgs e)
        {
            if (!pressed)
            {
                return;
            }

            pressed = false;
            header.ReleaseMouseCapture();

            if (header.IsMouseOver)
            {
                IsExpanded = !IsExpanded;
                e.Handled = true;
            }
        }

        private void OnHeaderKeyDown(object sender, KeyEventArgs e)
        {
            if (e.OriginalSource == header && (e.Key == Key.Enter || e.Key == Key.Space))
            {
                IsExpanded = !IsExpanded;
                e.Handled = true;
            }
        }

        private void OnHeaderMouseEnter(object sender, MouseEventArgs e) => FadeHover(1);

        private void OnHeaderMouseLeave(object sender, MouseEventArgs e) => FadeHover(0);

        private void FadeHover(double to)
        {
            if (hoverOverlay == null)
            {
                return;
            }

            if (SettingsCard.AnimationsEnabled)
            {
                hoverOverlay.BeginAnimation(OpacityProperty,
                    new DoubleAnimation(to, TimeSpan.FromMilliseconds(to > 0 ? 110 : 180)));
            }
            else
            {
                hoverOverlay.BeginAnimation(OpacityProperty, null);
                hoverOverlay.Opacity = to;
            }
        }
    }
}
