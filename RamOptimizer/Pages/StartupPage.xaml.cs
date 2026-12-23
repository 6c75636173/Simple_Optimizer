using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class StartupPage : Page
{
    List<StartEntry> _entries = new();
    bool _loading = true;

    public StartupPage() { InitializeComponent(); Loaded += async (_, _) => await Reload(); }

    void Notify(string text, InfoBarSeverity sev = InfoBarSeverity.Informational) { Info.Severity = sev; Info.Message = text; Info.IsOpen = true; }

    async Task Reload()
    {
        Busy.IsActive = true;
        var s = Settings.Current;
        _entries = await Task.Run(() => StartupApps.Collect(s.SvcOrig, s.Profile));
        Host.Children.Clear();
        _loading = true;
        foreach (var e in _entries) Host.Children.Add(Row(e));
        _loading = false;
        Busy.IsActive = false;
    }

    UIElement Row(StartEntry e)
    {
        var info = new StackPanel { Spacing = 2 };
        info.Children.Add(Ui.Text(e.Name, true));
        string sub = e.Type + (e.Hint != "" ? " · " + e.Hint : "") + (e.Ram > 0 ? " · " + e.RamText : "");
        info.Children.Add(Ui.Text(sub, false, 0.7));
        info.Children.Add(new TextBlock { Text = e.Cmd, Opacity = 0.5, FontSize = 12, TextTrimming = TextTrimming.CharacterEllipsis });
        var sw = new ToggleSwitch { IsOn = e.Enabled, OnContent = "", OffContent = "", MinWidth = 0, VerticalAlignment = VerticalAlignment.Center };
        sw.Toggled += (_, _) => { if (!_loading) Apply(e, sw.IsOn, sw); };
        var g = new Grid { ColumnSpacing = 16 };
        g.ColumnDefinitions.Add(new ColumnDefinition());
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        g.Children.Add(info);
        Grid.SetColumn(sw, 1);
        g.Children.Add(sw);
        return Ui.Card(g);
    }

    bool Apply(StartEntry e, bool on, ToggleSwitch sw)
    {
        try
        {
            StartupApps.Set(e, on, Settings.Current.SvcOrig);
            e.Enabled = on;
            Settings.Current.Save();
            return true;
        }
        catch (Exception ex)
        {
            Notify($"« {e.Name} » : {ex.Message}", InfoBarSeverity.Error);
            _loading = true; sw.IsOn = !on; _loading = false;
            return false;
        }
    }

    async void Refresh_Click(object sender, RoutedEventArgs e) => await Reload();

    async void Optional_Click(object sender, RoutedEventArgs e)
    {
        var todo = _entries.Where(x => x.Enabled && x.Hint == "Optionnel").ToList();
        if (todo.Count == 0) { Notify("Aucun programme optionnel actif."); return; }
        if (!await Ui.Ask(XamlRoot, "Désactiver les optionnels", string.Join("\n", todo.Select(x => "• " + x.Name)))) return;
        int errors = 0;
        foreach (var x in todo) { try { StartupApps.Set(x, false, Settings.Current.SvcOrig); } catch { errors++; } }
        Settings.Current.Save();
        await Reload();
        Notify(errors == 0 ? $"{todo.Count} élément(s) désactivé(s)." : $"{errors} erreur(s).", errors == 0 ? InfoBarSeverity.Success : InfoBarSeverity.Warning);
    }
}
