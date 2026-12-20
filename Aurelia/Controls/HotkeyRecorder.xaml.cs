using System;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media.Animation;
using Aurelia.Properties;

namespace Aurelia.Controls
{
    /// <summary>
    /// Shows a keyboard shortcut as key caps and lets the user record a new one.
    /// </summary>
    /// <remarks>
    /// While recording, every key press is swallowed (so Alt doesn't open menus and Tab doesn't move
    /// focus) and a shortcut is accepted once it has a non-modifier key plus at least one of
    /// Ctrl, Alt or Win; F13 to F24 are accepted on their own. Esc cancels, and so do moving focus
    /// to another control, clicking outside the box, and switching to another window.
    /// <see cref="RecordingStarted"/> and <see cref="RecordingEnded"/> bracket the recording so
    /// the owner can unregister its global hotkey meanwhile.
    /// </remarks>
    public partial class HotkeyRecorder : UserControl
    {
        private bool ending;
        private Window hostWindow;

        public HotkeyRecorder()
        {
            InitializeComponent();
            Unloaded += (_, _) => EndRecording(commit: null);
        }

        #region Properties

        public static readonly DependencyProperty HotkeyProperty = DependencyProperty.Register(
            nameof(Hotkey), typeof(string), typeof(HotkeyRecorder),
            new FrameworkPropertyMetadata(null, FrameworkPropertyMetadataOptions.BindsTwoWayByDefault,
                (d, _) => ((HotkeyRecorder)d).OnHotkeyChanged()));

        /// <summary>The canonical hotkey, e.g. "ctrl+alt+v".</summary>
        public string Hotkey
        {
            get => (string)GetValue(HotkeyProperty);
            set => SetValue(HotkeyProperty, value);
        }

        public static readonly DependencyProperty DefaultHotkeyProperty = DependencyProperty.Register(
            nameof(DefaultHotkey), typeof(string), typeof(HotkeyRecorder),
            new PropertyMetadata("ctrl+alt+v", (d, _) => ((HotkeyRecorder)d).OnHotkeyChanged()));

        /// <summary>What "Reset" restores.</summary>
        public string DefaultHotkey
        {
            get => (string)GetValue(DefaultHotkeyProperty);
            set => SetValue(DefaultHotkeyProperty, value);
        }

        private static readonly DependencyPropertyKey KeysPropertyKey = DependencyProperty.RegisterReadOnly(
            nameof(Keys), typeof(IReadOnlyList<string>), typeof(HotkeyRecorder), new PropertyMetadata(Array.Empty<string>()));

        public static readonly DependencyProperty KeysProperty = KeysPropertyKey.DependencyProperty;

        /// <summary>Labels of the current hotkey, one per key cap.</summary>
        public IReadOnlyList<string> Keys => (IReadOnlyList<string>)GetValue(KeysProperty);

        private static readonly DependencyPropertyKey LiveKeysPropertyKey = DependencyProperty.RegisterReadOnly(
            nameof(LiveKeys), typeof(IReadOnlyList<string>), typeof(HotkeyRecorder), new PropertyMetadata(Array.Empty<string>()));

        public static readonly DependencyProperty LiveKeysProperty = LiveKeysPropertyKey.DependencyProperty;

        /// <summary>The keys held down right now, while recording.</summary>
        public IReadOnlyList<string> LiveKeys => (IReadOnlyList<string>)GetValue(LiveKeysProperty);

        private static readonly DependencyPropertyKey IsRecordingPropertyKey = DependencyProperty.RegisterReadOnly(
            nameof(IsRecording), typeof(bool), typeof(HotkeyRecorder), new PropertyMetadata(false));

        public static readonly DependencyProperty IsRecordingProperty = IsRecordingPropertyKey.DependencyProperty;

        public bool IsRecording
        {
            get => (bool)GetValue(IsRecordingProperty);
            private set => SetValue(IsRecordingPropertyKey, value);
        }

        #endregion

        /// <summary>Raised when recording begins: unregister the global hotkey now.</summary>
        public event EventHandler RecordingStarted;

        /// <summary>Raised when recording ends, whether or not the hotkey changed.</summary>
        public event EventHandler RecordingEnded;

        private void OnHotkeyChanged()
        {
            SetValue(KeysPropertyKey, HotkeyText.ToLabels(Hotkey));

            if (ResetButton == null)
            {
                return;
            }

            ResetButton.Visibility = string.Equals(Hotkey, DefaultHotkey, StringComparison.OrdinalIgnoreCase)
                ? Visibility.Collapsed
                : Visibility.Visible;
        }

        private void ChangeButton_Click(object sender, RoutedEventArgs e) => StartRecording();

        private void ResetButton_Click(object sender, RoutedEventArgs e)
        {
            Hotkey = DefaultHotkey;
            ChangeButton.Focus();
        }

        private void StartRecording()
        {
            if (IsRecording)
            {
                return;
            }

            IsRecording = true;
            SetValue(LiveKeysPropertyKey, Array.Empty<string>());
            PromptText.Text = Strings.Hotkey_Prompt;
            PromptText.Foreground = (System.Windows.Media.Brush)FindResource("SettingsPrimaryTextBrush");

            DisplayPanel.Visibility = Visibility.Hidden;
            RecordPanel.Visibility = Visibility.Visible;

            if (SystemParameters.ClientAreaAnimation)
            {
                RecordGlow.BeginAnimation(OpacityProperty, new DoubleAnimation(1, 0.35, TimeSpan.FromMilliseconds(850))
                {
                    AutoReverse = true,
                    RepeatBehavior = RepeatBehavior.Forever,
                    EasingFunction = new SineEase { EasingMode = EasingMode.EaseInOut }
                });
            }

            hostWindow = Window.GetWindow(this);

            if (hostWindow != null)
            {
                hostWindow.Deactivated += HostWindow_Deactivated;
                hostWindow.PreviewMouseDown += HostWindow_PreviewMouseDown;
            }

            RecordingStarted?.Invoke(this, EventArgs.Empty);

            Dispatcher.BeginInvoke(new Action(() => Keyboard.Focus(RecordBox)),
                System.Windows.Threading.DispatcherPriority.Input);
        }

        private void HostWindow_Deactivated(object sender, EventArgs e) => EndRecording(commit: null);

        private void HostWindow_PreviewMouseDown(object sender, MouseButtonEventArgs e)
        {
            // A click anywhere outside the recording box cancels; a click on it just (re)focuses it.
            if (e.OriginalSource is DependencyObject source && RecordPanel.IsAncestorOf(source))
            {
                Keyboard.Focus(RecordBox);
                e.Handled = true;
                return;
            }

            EndRecording(commit: null);
        }

        /// <param name="commit">The new hotkey, or null to cancel.</param>
        private void EndRecording(string commit)
        {
            if (!IsRecording || ending)
            {
                return;
            }

            ending = true;

            try
            {
                IsRecording = false;

                if (hostWindow != null)
                {
                    hostWindow.Deactivated -= HostWindow_Deactivated;
                    hostWindow.PreviewMouseDown -= HostWindow_PreviewMouseDown;
                    hostWindow = null;
                }

                RecordGlow.BeginAnimation(OpacityProperty, null);
                RecordGlow.Opacity = 1;
                RecordPanel.Visibility = Visibility.Collapsed;
                DisplayPanel.Visibility = Visibility.Visible;

                if (commit != null)
                {
                    Hotkey = commit;
                }

                RecordingEnded?.Invoke(this, EventArgs.Empty);

                if (IsLoaded && IsKeyboardFocusWithin == false && Window.GetWindow(this)?.IsActive == true)
                {
                    ChangeButton.Focus();
                }
            }
            finally
            {
                ending = false;
            }
        }

        private static Key RealKey(KeyEventArgs e) => e.Key switch
        {
            Key.System => e.SystemKey,
            Key.ImeProcessed => e.ImeProcessedKey,
            Key.DeadCharProcessed => e.DeadCharProcessedKey,
            _ => e.Key
        };

        private static (bool ctrl, bool alt, bool shift, bool win) HeldModifiers()
        {
            ModifierKeys m = Keyboard.Modifiers;
            bool win = (m & ModifierKeys.Windows) != 0 || Keyboard.IsKeyDown(Key.LWin) || Keyboard.IsKeyDown(Key.RWin);
            return ((m & ModifierKeys.Control) != 0, (m & ModifierKeys.Alt) != 0, (m & ModifierKeys.Shift) != 0, win);
        }

        private void ShowLive(string keyName = null)
        {
            var (ctrl, alt, shift, win) = HeldModifiers();
            SetValue(LiveKeysPropertyKey, HotkeyText.ToLabels(HotkeyText.Compose(ctrl, alt, shift, win, keyName)));
        }

        private void ShowHint(string text)
        {
            PromptText.Text = text;
            PromptText.Foreground = (System.Windows.Media.Brush)FindResource("SettingsErrorBrush");
        }

        private void RecordBox_PreviewKeyDown(object sender, KeyEventArgs e)
        {
            if (!IsRecording)
            {
                return;
            }

            e.Handled = true;

            Key key = RealKey(e);
            var (ctrl, alt, shift, win) = HeldModifiers();

            if (key == Key.Escape && !ctrl && !alt && !shift && !win)
            {
                EndRecording(commit: null);
                return;
            }

            if (HotkeyText.IsModifier(key))
            {
                ShowLive();
                return;
            }

            string name = HotkeyText.KeyName(key);

            if (name == null)
            {
                ShowLive();
                ShowHint(Strings.Hotkey_Unsupported);
                return;
            }

            if (!(ctrl || alt || win) && !HotkeyText.IsStandaloneKey(name))
            {
                ShowLive(name);
                ShowHint(Strings.Hotkey_NeedModifier);
                return;
            }

            EndRecording(HotkeyText.Compose(ctrl, alt, shift, win, name));
        }

        private void RecordBox_PreviewKeyUp(object sender, KeyEventArgs e)
        {
            if (IsRecording)
            {
                e.Handled = true;
                ShowLive();
            }
        }

        private void RecordBox_LostKeyboardFocus(object sender, KeyboardFocusChangedEventArgs e)
        {
            // Tabbing (or otherwise moving focus) to another control cancels. Switching windows is
            // caught by Deactivated, and clicks outside the box by PreviewMouseDown.
            if (e.NewFocus is DependencyObject next && next != RecordBox && Window.GetWindow(next) == hostWindow)
            {
                EndRecording(commit: null);
            }
        }
    }
}
