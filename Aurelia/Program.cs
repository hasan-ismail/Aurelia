using Aurelia.AppLifecycle;
using Aurelia.Core.Interop;
using Aurelia.Helpers;
using System;
using System.Reflection;
using System.Threading;

namespace Aurelia
{
    public class Program
    {
        /// <summary>
        /// Names the single-instance mutex, the command pipe and the settings folder. Normally
        /// "Aurelia". A development build can run beside the installed copy, without touching its
        /// settings, by setting AURELIA_INSTANCE (letters, digits and dashes, e.g. "dev"), which
        /// gives it its own mutex, pipe and %LOCALAPPDATA%\Aurelia-dev folder.
        /// </summary>
        public static readonly string AppName = ResolveAppName();

        private static string ResolveAppName()
        {
            string instance = Environment.GetEnvironmentVariable("AURELIA_INSTANCE");

            bool valid = !string.IsNullOrEmpty(instance) && instance.Length <= 32 &&
                         System.Linq.Enumerable.All(instance, c => char.IsAsciiLetterOrDigit(c) || c == '-');

            return valid ? "Aurelia-" + instance : "Aurelia";
        }
        /// <summary>
        /// Filename of the running executable, without extension. Derived rather than hardcoded so
        /// it cannot go stale if the assembly is renamed.
        /// </summary>
        public static string AppHostName { get; } =
            System.IO.Path.GetFileNameWithoutExtension(Environment.ProcessPath) ?? "AureliaFlyouts";

        [STAThread]
        private static void Main(string[] args)
        {
            Thread thread = new(() => {
                AppLifecycleManager.StartApplication(args, () =>
                {
                    // PrepareToDie covers the orderly exits; this catches the rest so a
                    // debounced settings write is never silently dropped.
                    AppDomain.CurrentDomain.ProcessExit += (_, _) => Helpers.SettingsStore.Flush();

                    NativeFlyoutHandler.Instance = new NativeFlyoutHandler();
                    NativeFlyoutHandler.Instance.Initialize();

                    LocalizationHelper.Initialize();

                    var app = new App();
                    app.Run();
                });
            });

            // WPF needs an STA thread of its own for the UI.
            thread.SetApartmentState(ApartmentState.STA);
            thread.Start();
        }

        internal static void RunCommand(RunCommandType runCommandType)
        {
            switch (runCommandType)
            {
                case RunCommandType.ShowSettings:
                    {
                        if (FlyoutHandler.HasInitialized)
                        {
                            FlyoutHandler.ShowSettingsWindow();
                        }
                        else
                        {
                            FlyoutHandler.Initialized += (_, __) => FlyoutHandler.ShowSettingsWindow();
                        }
                        break;
                    }
                case RunCommandType.RestoreDefault:
                    {
                        NativeFlyoutHandler.Instance.VerifyNativeFlyoutCreated();
                        FlyoutHandler.SafelyExitApplication();
                        break;
                    }
                case RunCommandType.SafeExit:
                    {
                        FlyoutHandler.SafelyExitApplication();
                        break;
                    }
                case RunCommandType.AppUpdated:
                    {
                        //if (AppLifecycleManager.IsBuildBetaChannel)
                        //{
                        //    MessageBox.Show("App update successfully!", AppName);
                        //}

                        break;
                    }
                default:
                    break;
            }
        }

        public static string AppVersion
        {
            get => Assembly.GetExecutingAssembly().GetName().Version.ToString();
        }

        /// <summary>
        /// The copyright line shown in About. Read from the assembly so it stays in step with the
        /// Copyright property in Directory.Build.props rather than being duplicated here.
        /// </summary>
        public static string Copyright
        {
            get => Assembly.GetExecutingAssembly()
                .GetCustomAttribute<AssemblyCopyrightAttribute>()?.Copyright ?? string.Empty;
        }
    }

    internal enum RunCommandType
    {
        ShowSettings = 0,
        RestoreDefault = 1,
        SafeExit = 2,
        AppUpdated = 3
    }
}
