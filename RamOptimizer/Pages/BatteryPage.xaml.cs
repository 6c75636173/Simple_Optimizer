using Microsoft.UI;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace RamOptimizer.Pages;

public sealed partial class BatteryPage : Page
{
    readonly DispatcherTimer _timer = new() { Interval = TimeSpan.FromSeconds(4) };
    bool _loading = true, _busy;
    List<PowerPlan> _plans = new();

    public BatteryPage()
    {
        InitializeComponent();
        Loaded += async (_, _) => { await Init(); await Refresh(); _timer.Start(); };
        Unloaded += (_, _) => _timer.Stop();
        _timer.Tick += async (_, _) => await Refresh();
    }

    async Task Init()
    {
        var s = Settings.Current;
        _plans = await Task.Run(BatteryInfo.Plans);
        foreach (var box in new[] { PlanAc, PlanBat })
        {
            box.Items.Clear();
            foreach (var p in _plans) box.Items.Add(new ComboBoxItem { Content = p.Name, Tag = p.Guid });
        }
        Select(PlanAc, s.PlanAc); Select(PlanBat, s.PlanBattery);
        AutoPlan.IsOn = s.AutoPlan; LowAlert.IsOn = s.LowAlert; LowLimit.Value = s.LowLimit;
        ChargeAlert.IsOn = s.ChargeAlert; ChargeLimit.Value = s.ChargeLimit;
        _loading = false;
    }

    static void Select(ComboBox box, string guid) =>
        box.SelectedItem = box.Items.Cast<ComboBoxItem>().FirstOrDefault(i => (string)i.Tag == guid) ?? (box.Items.Count > 0 ? box.Items[0] : null);

    async Task Refresh()
    {
        if (_busy) return;
        _busy = true;
        var (b, procs) = await Task.Run(() => (BatteryInfo.Read(), Processes.Snapshot().OrderByDescending(p => p.Cpu).Take(5).ToList()));
        _plans = await Task.Run(BatteryInfo.Plans);
        _busy = false;
        NoBattery.Visibility = b.HasBattery ? Visibility.Collapsed : Visibility.Visible;
        Main.Visibility = b.HasBattery ? Visibility.Visible : Visibility.Collapsed;
        if (!b.HasBattery) return;

        Ring.Value = b.Percent; Pct.Text = $"{b.Percent} %";
        State.Text = b.AcOnline ? (b.Charging ? "Sur secteur · en charge" : b.Percent >= 98 ? "Sur secteur · chargée" : "Sur secteur") : "Sur batterie";
        var parts = new List<string>();
        if (!b.AcOnline && b.SecondsLeft is int sec) parts.Add("Autonomie estimée : " + BatteryInfo.Duration(sec));
        if (b.PowerWatts is double w) parts.Add((w > 0 ? "Charge : " : "Consommation : ") + $"{Math.Abs(w):0.0} W");
        if (b.Volts is double v) parts.Add($"{v:0.0} V");
        if (b.RemainingMwh is long r && b.FullMwh is long f) parts.Add($"{r / 1000.0:0.0} / {f / 1000.0:0.0} Wh");
        Detail.Text = string.Join(" · ", parts);

        if (b.HealthPercent is double h)
        {
            Health.Text = $"{h:0} %"; HealthBar.Value = Math.Min(h, 100);
            var (text, color) = h >= 80 ? ("Bonne", Windows.UI.Color.FromArgb(255, 48, 209, 88))
                              : h >= 60 ? ("Usée", Windows.UI.Color.FromArgb(255, 255, 159, 10))
                              : ("À remplacer bientôt", Windows.UI.Color.FromArgb(255, 255, 69, 58));
            HealthVerdict.Text = text; HealthVerdict.Foreground = new SolidColorBrush(color);
            HealthDetail.Text = $"{b.FullMwh / 1000.0:0.0} Wh aujourd'hui pour {b.DesignMwh / 1000.0:0.0} Wh à l'origine"
                              + (b.Cycles is int c ? $" · {c} cycles" : "") + (b.Maker != "" ? $" · {b.Maker}" : "");
        }
        else { Health.Text = "–"; HealthVerdict.Text = "Non disponible"; HealthDetail.Text = "Ce portable ne communique pas ses capacités à Windows."; }

        var active = _plans.FirstOrDefault(p => p.Active);
        ActivePlan.Text = active == null ? "" : "Plan actif : " + active.Name;
        Drain.Text = string.Join("\n", procs.Where(p => p.Cpu >= 0.5).Select(p => $"• {p.Name} : {p.Cpu:0.0} % du processeur")) is { Length: > 0 } t
            ? t : "Aucun programme ne consomme beaucoup en ce moment.";
    }

    void AutoPlan_Toggled(object sender, RoutedEventArgs e)
    {
        if (_loading) return;
        Settings.Current.AutoPlan = AutoPlan.IsOn; Settings.Current.Save();
        if (AutoPlan.IsOn) PowerMonitor.ApplyPlanNow(BatteryInfo.Read().AcOnline);
    }

    void Plan_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (_loading) return;
        Settings.Current.PlanAc = (PlanAc.SelectedItem as ComboBoxItem)?.Tag as string ?? "";
        Settings.Current.PlanBattery = (PlanBat.SelectedItem as ComboBoxItem)?.Tag as string ?? "";
        Settings.Current.Save();
    }

    void Alerts_Changed(object sender, RoutedEventArgs e)
    {
        if (_loading) return;
        Settings.Current.LowAlert = LowAlert.IsOn; Settings.Current.ChargeAlert = ChargeAlert.IsOn; Settings.Current.Save();
    }

    void Limit_Changed(NumberBox sender, NumberBoxValueChangedEventArgs args)
    {
        if (_loading || double.IsNaN(sender.Value)) return;
        if (sender == LowLimit) Settings.Current.LowLimit = (int)sender.Value; else Settings.Current.ChargeLimit = (int)sender.Value;
        Settings.Current.Save();
    }

    async void Report_Click(object sender, RoutedEventArgs e)
    {
        Busy.IsActive = true;
        var path = await Task.Run(BatteryInfo.ReportPath);
        Busy.IsActive = false;
        if (path == null) { await Ui.Ask(XamlRoot, "Rapport impossible", "Windows n'a pas pu générer le rapport de batterie.", false); return; }
        System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(path) { UseShellExecute = true });
    }
}
