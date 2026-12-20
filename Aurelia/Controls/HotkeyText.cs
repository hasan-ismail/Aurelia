using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Windows.Input;

namespace Aurelia.Controls
{
    /// <summary>
    /// Converts between WPF keys and Aurelia Voice's canonical hotkey strings, which look like
    /// "ctrl+alt+shift+win+key" (modifiers in that order, everything lowercase).
    /// </summary>
    public static class HotkeyText
    {
        private static readonly Dictionary<Key, string> Named = new()
        {
            [Key.Space] = "space",
            [Key.Enter] = "enter",
            [Key.Tab] = "tab",
            [Key.Escape] = "esc",
            [Key.Back] = "backspace",
            [Key.Delete] = "delete",
            [Key.Insert] = "insert",
            [Key.Home] = "home",
            [Key.End] = "end",
            [Key.PageUp] = "pageup",
            [Key.PageDown] = "pagedown",
            [Key.Up] = "up",
            [Key.Down] = "down",
            [Key.Left] = "left",
            [Key.Right] = "right",
            [Key.Pause] = "pause",
            [Key.PrintScreen] = "printscreen",
            [Key.OemTilde] = "`",
            [Key.OemMinus] = "-",
            [Key.OemPlus] = "=",
            [Key.OemOpenBrackets] = "[",
            [Key.OemCloseBrackets] = "]",
            [Key.OemPipe] = "\\",
            [Key.OemSemicolon] = ";",
            [Key.OemQuotes] = "'",
            [Key.OemComma] = ",",
            [Key.OemPeriod] = ".",
            [Key.OemQuestion] = "/",
        };

        private static readonly Dictionary<string, string> Pretty = new()
        {
            ["ctrl"] = "Ctrl",
            ["alt"] = "Alt",
            ["shift"] = "Shift",
            ["win"] = "Win",
            ["space"] = "Space",
            ["enter"] = "Enter",
            ["tab"] = "Tab",
            ["esc"] = "Esc",
            ["backspace"] = "Backspace",
            ["delete"] = "Delete",
            ["insert"] = "Insert",
            ["home"] = "Home",
            ["end"] = "End",
            ["pageup"] = "Page Up",
            ["pagedown"] = "Page Down",
            ["up"] = "Up",
            ["down"] = "Down",
            ["left"] = "Left",
            ["right"] = "Right",
            ["pause"] = "Pause",
            ["printscreen"] = "Print Screen",
        };

        private static readonly string[] ModifierOrder = { "ctrl", "alt", "shift", "win" };

        /// <summary>True for Ctrl, Alt, Shift and the Windows keys on either side.</summary>
        public static bool IsModifier(Key key) => key is
            Key.LeftCtrl or Key.RightCtrl or Key.LeftAlt or Key.RightAlt or
            Key.LeftShift or Key.RightShift or Key.LWin or Key.RWin;

        /// <summary>The canonical name of a non-modifier key, or null if it can't be used.</summary>
        public static string KeyName(Key key)
        {
            if (key >= Key.A && key <= Key.Z)
            {
                return ((char)('a' + (key - Key.A))).ToString();
            }

            if (key >= Key.D0 && key <= Key.D9)
            {
                return ((char)('0' + (key - Key.D0))).ToString();
            }

            if (key >= Key.NumPad0 && key <= Key.NumPad9)
            {
                return "numpad" + (key - Key.NumPad0).ToString(CultureInfo.InvariantCulture);
            }

            if (key >= Key.F1 && key <= Key.F24)
            {
                return "f" + (key - Key.F1 + 1).ToString(CultureInfo.InvariantCulture);
            }

            return Named.TryGetValue(key, out string name) ? name : null;
        }

        /// <summary>F13 to F24 are free on almost every keyboard, so they may be used alone.</summary>
        public static bool IsStandaloneKey(string keyName) =>
            keyName != null && keyName.Length >= 3 && keyName[0] == 'f'
            && int.TryParse(keyName.AsSpan(1), NumberStyles.None, CultureInfo.InvariantCulture, out int n)
            && n is >= 13 and <= 24;

        /// <summary>Builds "ctrl+alt+shift+win+key" from the held modifiers and a key name.</summary>
        public static string Compose(bool ctrl, bool alt, bool shift, bool win, string keyName)
        {
            var parts = new List<string>(5);
            if (ctrl) parts.Add("ctrl");
            if (alt) parts.Add("alt");
            if (shift) parts.Add("shift");
            if (win) parts.Add("win");
            if (!string.IsNullOrEmpty(keyName)) parts.Add(keyName);
            return string.Join("+", parts);
        }

        /// <summary>Splits a canonical hotkey into display labels, e.g. ["Ctrl", "Alt", "V"].</summary>
        public static IReadOnlyList<string> ToLabels(string hotkey)
        {
            if (string.IsNullOrWhiteSpace(hotkey))
            {
                return Array.Empty<string>();
            }

            // "+" itself is never a key name ("=" is), so splitting on it is safe.
            string[] parts = hotkey.Trim().ToLowerInvariant()
                .Split('+', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);

            IEnumerable<string> modifiers = ModifierOrder.Where(parts.Contains);
            IEnumerable<string> keys = parts.Where(p => !ModifierOrder.Contains(p));

            return modifiers.Concat(keys).Select(Label).ToList();
        }

        /// <summary>The label for one canonical part: "ctrl" → "Ctrl", "f13" → "F13", "numpad5" → "Num 5".</summary>
        public static string Label(string part)
        {
            if (Pretty.TryGetValue(part, out string pretty))
            {
                return pretty;
            }

            if (part.StartsWith("numpad", StringComparison.Ordinal) && part.Length > 6)
            {
                return "Num " + part.Substring(6);
            }

            if (part.Length >= 2 && part[0] == 'f' && char.IsDigit(part[1]))
            {
                return "F" + part.Substring(1);
            }

            return part.Length == 1 ? part.ToUpperInvariant() : CultureInfo.InvariantCulture.TextInfo.ToTitleCase(part);
        }
    }
}
