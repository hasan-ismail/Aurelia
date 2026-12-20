using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Automation.Provider;

namespace Aurelia.Controls
{
    /// <summary>
    /// Lets screen readers and UI Automation see a settings card by its header, and press it when
    /// it is clickable.
    /// </summary>
    public class SettingsCardAutomationPeer : FrameworkElementAutomationPeer, IInvokeProvider
    {
        public SettingsCardAutomationPeer(SettingsCard owner) : base(owner)
        {
        }

        private SettingsCard Card => (SettingsCard)Owner;

        protected override string GetClassNameCore() => Owner.GetType().Name;

        protected override AutomationControlType GetAutomationControlTypeCore() =>
            Card.IsClickEnabled ? AutomationControlType.Button : AutomationControlType.Group;

        protected override string GetNameCore()
        {
            string name = base.GetNameCore();
            return string.IsNullOrEmpty(name) ? Card.Header as string ?? string.Empty : name;
        }

        protected override string GetHelpTextCore()
        {
            string help = base.GetHelpTextCore();
            return string.IsNullOrEmpty(help) ? Card.Description as string ?? string.Empty : help;
        }

        public override object GetPattern(PatternInterface patternInterface) =>
            patternInterface == PatternInterface.Invoke && Card.IsClickEnabled ? this : base.GetPattern(patternInterface);

        void IInvokeProvider.Invoke()
        {
            if (Card.IsEnabled)
            {
                Card.PerformClick();
            }
        }
    }

    /// <summary>Exposes a settings expander as an expandable group named by its header.</summary>
    public class SettingsExpanderAutomationPeer : FrameworkElementAutomationPeer, IExpandCollapseProvider
    {
        public SettingsExpanderAutomationPeer(SettingsExpander owner) : base(owner)
        {
        }

        private SettingsExpander Expander => (SettingsExpander)Owner;

        protected override string GetClassNameCore() => nameof(SettingsExpander);

        protected override AutomationControlType GetAutomationControlTypeCore() => AutomationControlType.Group;

        protected override string GetNameCore()
        {
            string name = base.GetNameCore();
            return string.IsNullOrEmpty(name) ? Expander.Header as string ?? string.Empty : name;
        }

        public override object GetPattern(PatternInterface patternInterface) =>
            patternInterface == PatternInterface.ExpandCollapse ? this : base.GetPattern(patternInterface);

        public ExpandCollapseState ExpandCollapseState =>
            Expander.IsExpanded ? ExpandCollapseState.Expanded : ExpandCollapseState.Collapsed;

        public void Expand() => Expander.IsExpanded = true;

        public void Collapse() => Expander.IsExpanded = false;
    }
}

namespace Aurelia.Controls
{
    /// <summary>
    /// A settings group is a plain labelled group: its cards are exposed as themselves rather than
    /// as anonymous "items", so each keeps its own name and actions.
    /// </summary>
    public class SettingsGroupAutomationPeer : System.Windows.Automation.Peers.FrameworkElementAutomationPeer
    {
        public SettingsGroupAutomationPeer(SettingsGroup owner) : base(owner)
        {
        }

        protected override string GetClassNameCore() => nameof(SettingsGroup);

        protected override System.Windows.Automation.Peers.AutomationControlType GetAutomationControlTypeCore() =>
            System.Windows.Automation.Peers.AutomationControlType.Group;

        protected override string GetNameCore()
        {
            string name = base.GetNameCore();
            return string.IsNullOrEmpty(name) ? ((SettingsGroup)Owner).Header as string ?? string.Empty : name;
        }
    }
}
