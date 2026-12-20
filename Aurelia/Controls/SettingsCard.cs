using System;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Animation;

namespace Aurelia.Controls
{
    /// <summary>Where a <see cref="SettingsCard"/> puts its content.</summary>
    public enum SettingsCardContentPlacement
    {
        /// <summary>Right-aligned beside the header, moving underneath it when the card gets narrow.</summary>
        Right,

        /// <summary>Always underneath the header, for wide content such as pickers and grids.</summary>
        Below
    }

    /// <summary>
    /// One row of the settings window: an icon, a header, a plain-words description and a control.
    /// </summary>
    /// <remarks>
    /// Modelled on the Windows 11 Settings card. With <see cref="IsClickEnabled"/> the whole card
    /// becomes a button (raising <see cref="Click"/> and running <see cref="Command"/>), except over
    /// its content, so a toggle or combo box inside a clickable card still works on its own.
    /// </remarks>
    [TemplatePart(Name = PartContent, Type = typeof(ContentPresenter))]
    [TemplatePart(Name = PartHoverOverlay, Type = typeof(UIElement))]
    public class SettingsCard : ContentControl
    {
        private const string PartContent = "PART_Content";
        private const string PartHoverOverlay = "PART_HoverOverlay";

        private ContentPresenter contentPresenter;
        private UIElement hoverOverlay;

        static SettingsCard()
        {
            DefaultStyleKeyProperty.OverrideMetadata(typeof(SettingsCard), new FrameworkPropertyMetadata(typeof(SettingsCard)));
        }

        public SettingsCard()
        {
            SizeChanged += (_, e) =>
            {
                if (e.WidthChanged)
                {
                    UpdateLayoutMode();
                }
            };
        }

        /// <summary>True when the Windows "Show animations" setting allows motion.</summary>
        internal static bool AnimationsEnabled => SystemParameters.ClientAreaAnimation;

        #region Dependency properties

        public static readonly DependencyProperty HeaderProperty = DependencyProperty.Register(
            nameof(Header), typeof(object), typeof(SettingsCard),
            new PropertyMetadata(null, (d, _) => ((SettingsCard)d).OnHeaderOrContentChanged()));

        public object Header
        {
            get => GetValue(HeaderProperty);
            set => SetValue(HeaderProperty, value);
        }

        public static readonly DependencyProperty DescriptionProperty = DependencyProperty.Register(
            nameof(Description), typeof(object), typeof(SettingsCard),
            new PropertyMetadata(null, (d, _) => ((SettingsCard)d).UpdateLayoutMode()));

        /// <summary>A short sentence, shown in caption style under the header.</summary>
        public object Description
        {
            get => GetValue(DescriptionProperty);
            set => SetValue(DescriptionProperty, value);
        }

        public static readonly DependencyProperty IconProperty = DependencyProperty.Register(
            nameof(Icon), typeof(string), typeof(SettingsCard), new PropertyMetadata(null));

        /// <summary>A Segoe MDL2 / Fluent icon glyph.</summary>
        public string Icon
        {
            get => (string)GetValue(IconProperty);
            set => SetValue(IconProperty, value);
        }

        public static readonly DependencyProperty IconContentProperty = DependencyProperty.Register(
            nameof(IconContent), typeof(object), typeof(SettingsCard), new PropertyMetadata(null));

        /// <summary>Anything else to show in the icon slot, such as a key cap. Wins over <see cref="Icon"/>.</summary>
        public object IconContent
        {
            get => GetValue(IconContentProperty);
            set => SetValue(IconContentProperty, value);
        }

        public static readonly DependencyProperty IsClickEnabledProperty = DependencyProperty.Register(
            nameof(IsClickEnabled), typeof(bool), typeof(SettingsCard),
            new PropertyMetadata(false, (d, e) => ((SettingsCard)d).Focusable = (bool)e.NewValue));

        public bool IsClickEnabled
        {
            get => (bool)GetValue(IsClickEnabledProperty);
            set => SetValue(IsClickEnabledProperty, value);
        }

        public static readonly DependencyProperty ActionIconProperty = DependencyProperty.Register(
            nameof(ActionIcon), typeof(string), typeof(SettingsCard),
            new PropertyMetadata(Utilities.CommonGlyphs.ChevronRight));

        /// <summary>Glyph shown at the far right of a clickable card (a chevron by default).</summary>
        public string ActionIcon
        {
            get => (string)GetValue(ActionIconProperty);
            set => SetValue(ActionIconProperty, value);
        }

        public static readonly DependencyProperty CommandProperty = DependencyProperty.Register(
            nameof(Command), typeof(ICommand), typeof(SettingsCard), new PropertyMetadata(null));

        public ICommand Command
        {
            get => (ICommand)GetValue(CommandProperty);
            set => SetValue(CommandProperty, value);
        }

        public static readonly DependencyProperty CommandParameterProperty = DependencyProperty.Register(
            nameof(CommandParameter), typeof(object), typeof(SettingsCard), new PropertyMetadata(null));

        public object CommandParameter
        {
            get => GetValue(CommandParameterProperty);
            set => SetValue(CommandParameterProperty, value);
        }

        public static readonly DependencyProperty ContentPlacementProperty = DependencyProperty.Register(
            nameof(ContentPlacement), typeof(SettingsCardContentPlacement), typeof(SettingsCard),
            new PropertyMetadata(SettingsCardContentPlacement.Right, (d, _) => ((SettingsCard)d).UpdateLayoutMode()));

        public SettingsCardContentPlacement ContentPlacement
        {
            get => (SettingsCardContentPlacement)GetValue(ContentPlacementProperty);
            set => SetValue(ContentPlacementProperty, value);
        }

        public static readonly DependencyProperty WrapThresholdProperty = DependencyProperty.Register(
            nameof(WrapThreshold), typeof(double), typeof(SettingsCard),
            new PropertyMetadata(476.0, (d, _) => ((SettingsCard)d).UpdateLayoutMode()));

        /// <summary>Below this width, right-placed content moves under the header.</summary>
        public double WrapThreshold
        {
            get => (double)GetValue(WrapThresholdProperty);
            set => SetValue(WrapThresholdProperty, value);
        }

        public static readonly DependencyProperty CornerRadiusProperty = DependencyProperty.Register(
            nameof(CornerRadius), typeof(CornerRadius), typeof(SettingsCard), new PropertyMetadata(new CornerRadius(8)));

        public CornerRadius CornerRadius
        {
            get => (CornerRadius)GetValue(CornerRadiusProperty);
            set => SetValue(CornerRadiusProperty, value);
        }

        private static readonly DependencyPropertyKey IsPressedPropertyKey = DependencyProperty.RegisterReadOnly(
            nameof(IsPressed), typeof(bool), typeof(SettingsCard), new PropertyMetadata(false));

        public static readonly DependencyProperty IsPressedProperty = IsPressedPropertyKey.DependencyProperty;

        public bool IsPressed
        {
            get => (bool)GetValue(IsPressedProperty);
            private set => SetValue(IsPressedPropertyKey, value);
        }

        private static readonly DependencyPropertyKey IsWrappedPropertyKey = DependencyProperty.RegisterReadOnly(
            nameof(IsWrapped), typeof(bool), typeof(SettingsCard), new PropertyMetadata(false));

        public static readonly DependencyProperty IsWrappedProperty = IsWrappedPropertyKey.DependencyProperty;

        /// <summary>True while the content sits under the header rather than beside it.</summary>
        public bool IsWrapped
        {
            get => (bool)GetValue(IsWrappedProperty);
            private set => SetValue(IsWrappedPropertyKey, value);
        }

        #endregion

        public static readonly RoutedEvent ClickEvent = EventManager.RegisterRoutedEvent(
            nameof(Click), RoutingStrategy.Bubble, typeof(RoutedEventHandler), typeof(SettingsCard));

        public event RoutedEventHandler Click
        {
            add => AddHandler(ClickEvent, value);
            remove => RemoveHandler(ClickEvent, value);
        }

        public override void OnApplyTemplate()
        {
            base.OnApplyTemplate();

            contentPresenter = GetTemplateChild(PartContent) as ContentPresenter;
            hoverOverlay = GetTemplateChild(PartHoverOverlay) as UIElement;

            if (hoverOverlay != null)
            {
                hoverOverlay.Opacity = 0;
            }

            UpdateLayoutMode();
        }

        protected override void OnContentChanged(object oldContent, object newContent)
        {
            base.OnContentChanged(oldContent, newContent);
            OnHeaderOrContentChanged();
        }

        private void OnHeaderOrContentChanged()
        {
            // Screen readers announce a control by its name; the card's header is that name.
            if (Content is FrameworkElement element && Header is string header
                && string.IsNullOrEmpty(AutomationProperties.GetName(element)))
            {
                AutomationProperties.SetName(element, header);
            }

            UpdateLayoutMode();
        }

        /// <summary>
        /// Places the content beside or under the header. Done in code rather than with template
        /// triggers because it depends on the card's live width.
        /// </summary>
        protected virtual void UpdateLayoutMode()
        {
            if (contentPresenter == null)
            {
                return;
            }

            bool hasText = Header != null || Description != null;
            bool below = ContentPlacement == SettingsCardContentPlacement.Below
                         || (ActualWidth > 0 && ActualWidth < WrapThreshold);

            IsWrapped = below && hasText;

            if (!hasText)
            {
                Grid.SetRow(contentPresenter, 0);
                Grid.SetColumn(contentPresenter, 1);
                Grid.SetColumnSpan(contentPresenter, 3);
                contentPresenter.Margin = new Thickness(0);
                contentPresenter.HorizontalAlignment = HorizontalContentAlignment;
            }
            else if (below)
            {
                Grid.SetRow(contentPresenter, 1);
                Grid.SetColumn(contentPresenter, 1);
                Grid.SetColumnSpan(contentPresenter, 3);
                contentPresenter.Margin = new Thickness(0, Content == null ? 0 : 12, 0, 0);
                contentPresenter.HorizontalAlignment = HorizontalContentAlignment;
            }
            else
            {
                Grid.SetRow(contentPresenter, 0);
                Grid.SetColumn(contentPresenter, 2);
                Grid.SetColumnSpan(contentPresenter, 1);
                contentPresenter.Margin = new Thickness(Content == null ? 0 : 16, 0, 0, 0);
                contentPresenter.HorizontalAlignment = HorizontalAlignment.Right;
            }
        }

        #region Hover and click

        protected override void OnMouseEnter(MouseEventArgs e)
        {
            base.OnMouseEnter(e);
            FadeHover(1);
        }

        protected override void OnMouseLeave(MouseEventArgs e)
        {
            base.OnMouseLeave(e);
            FadeHover(0);
            IsPressed = false;
        }

        private void FadeHover(double to)
        {
            if (hoverOverlay == null)
            {
                return;
            }

            if (AnimationsEnabled)
            {
                var animation = new DoubleAnimation(to, TimeSpan.FromMilliseconds(to > 0 ? 110 : 180))
                {
                    EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
                };
                hoverOverlay.BeginAnimation(OpacityProperty, animation);
            }
            else
            {
                hoverOverlay.BeginAnimation(OpacityProperty, null);
                hoverOverlay.Opacity = to;
            }
        }

        /// <summary>True when the click landed on the card's own control rather than its body.</summary>
        private bool IsFromContent(object originalSource)
        {
            if (contentPresenter == null || originalSource is not DependencyObject node)
            {
                return false;
            }

            while (node != null && node != this)
            {
                if (node == contentPresenter)
                {
                    return true;
                }

                node = node is Visual or System.Windows.Media.Media3D.Visual3D
                    ? VisualTreeHelper.GetParent(node)
                    : LogicalTreeHelper.GetParent(node);
            }

            return false;
        }

        protected override void OnMouseLeftButtonDown(MouseButtonEventArgs e)
        {
            base.OnMouseLeftButtonDown(e);

            if (!IsClickEnabled || e.Handled || IsFromContent(e.OriginalSource))
            {
                return;
            }

            Focus();
            CaptureMouse();
            IsPressed = true;
            e.Handled = true;
        }

        protected override void OnMouseLeftButtonUp(MouseButtonEventArgs e)
        {
            base.OnMouseLeftButtonUp(e);

            if (!IsMouseCaptured)
            {
                return;
            }

            bool wasPressed = IsPressed;
            ReleaseMouseCapture();
            IsPressed = false;

            if (wasPressed && IsMouseOver)
            {
                e.Handled = true;
                RaiseClick();
            }
        }

        protected override void OnLostMouseCapture(MouseEventArgs e)
        {
            base.OnLostMouseCapture(e);
            IsPressed = false;
        }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            base.OnKeyDown(e);

            if (IsClickEnabled && !e.Handled && e.OriginalSource == this && (e.Key == Key.Enter || e.Key == Key.Space))
            {
                e.Handled = true;
                RaiseClick();
            }
        }

        /// <summary>Clicks the card as if the user had, e.g. from UI Automation.</summary>
        internal void PerformClick() => RaiseClick();

        protected override System.Windows.Automation.Peers.AutomationPeer OnCreateAutomationPeer() =>
            new SettingsCardAutomationPeer(this);

        protected virtual void RaiseClick()
        {
            RaiseEvent(new RoutedEventArgs(ClickEvent, this));

            if (Command?.CanExecute(CommandParameter) == true)
            {
                Command.Execute(CommandParameter);
            }
        }

        #endregion
    }

    /// <summary>
    /// A large square-ish card for a whole feature on the General page: icon badge, name, a live
    /// status line and the feature's master switch. The body navigates; the switch toggles.
    /// </summary>
    public class FeatureTile : SettingsCard
    {
        static FeatureTile()
        {
            DefaultStyleKeyProperty.OverrideMetadata(typeof(FeatureTile), new FrameworkPropertyMetadata(typeof(FeatureTile)));
        }

        public static readonly DependencyProperty IsActiveProperty = DependencyProperty.Register(
            nameof(IsActive), typeof(bool), typeof(FeatureTile), new PropertyMetadata(false));

        /// <summary>Whether the feature is on: lights the icon badge in the accent colour.</summary>
        public bool IsActive
        {
            get => (bool)GetValue(IsActiveProperty);
            set => SetValue(IsActiveProperty, value);
        }

        public static readonly DependencyProperty FooterProperty = DependencyProperty.Register(
            nameof(Footer), typeof(object), typeof(FeatureTile), new PropertyMetadata(null));

        public object Footer
        {
            get => GetValue(FooterProperty);
            set => SetValue(FooterProperty, value);
        }

        protected override void UpdateLayoutMode()
        {
            // The tile's switch always sits in its top-right corner.
        }
    }
}
