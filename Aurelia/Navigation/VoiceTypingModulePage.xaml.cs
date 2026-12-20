using System;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using Aurelia.Properties;
using Aurelia.Voice;
using Microsoft.Win32;

namespace Aurelia.Navigation
{
    /// <summary>Settings for Aurelia Voice: status, shortcut, speech, typing, overlay and paths.</summary>
    public partial class VoiceTypingModulePage : Page
    {
        public VoiceTypingModulePage()
        {
            InitializeComponent();
        }

        private static VoiceTypingService Voice => FlyoutHandler.Instance?.VoiceTyping;

        // The global hotkey is released while a new one is being recorded, so pressing the current
        // shortcut in the recorder records it instead of starting dictation.
        private void Recorder_RecordingStarted(object sender, EventArgs e) => Voice?.SuspendHotkey();

        private void Recorder_RecordingEnded(object sender, EventArgs e) => Voice?.ResumeHotkey();

        private void Browse_Click(object sender, RoutedEventArgs e)
        {
            if (Voice is not { } voice || sender is not FrameworkElement { Tag: string which })
            {
                return;
            }

            bool python = which == "python";
            string current = python ? voice.PythonPath : voice.ModelsRoot;

            var dialog = new OpenFolderDialog
            {
                Title = python ? Strings.Voice_BrowsePythonTitle : Strings.Voice_BrowseModelsTitle,
                Multiselect = false
            };

            if (!string.IsNullOrWhiteSpace(current) && Directory.Exists(current))
            {
                dialog.InitialDirectory = current;
            }

            if (dialog.ShowDialog(Window.GetWindow(this)) == true)
            {
                if (python)
                {
                    voice.PythonPath = dialog.FolderName;
                }
                else
                {
                    voice.ModelsRoot = dialog.FolderName;
                }
            }
        }
    }
}
