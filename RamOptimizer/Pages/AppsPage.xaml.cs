using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class AppsPage : Page
{
    public AppsPage() { InitializeComponent(); Loaded += async (_, _) => await Reload(); }

    void Notify(string text, InfoBarSeverity sev = InfoBarSeverity.Informational) { Info.Severity = sev; Info.Message = text; Info.IsOpen = true; }

    async void Refresh_Click(object sender, RoutedEventArgs e) => await Reload();

    async Task Reload()
    {
        Busy.IsActive = true; Summary.Text = "Lecture des applications…";
        var apps = await Task.Run(Apps.List);
        Busy.IsActive = false; Summary.Text = $"{apps.Count} application(s) retirable(s)";
        Host.Children.Clear();
        Host.Children.Add(new TextBlock { Text = "Installées", Style = (Style)Application.Current.Resources["SubtitleTextBlockStyle"] });
        foreach (var a in apps) Host.Children.Add(Row(a.Friendly, (a.Risk == "safe" ? "Sans risque" : "À vérifier") + " · " + a.Desc, "Supprimer", async () => await Remove(a)));
        if (apps.Count == 0) Host.Children.Add(Ui.Text("Aucune application de la liste n'est installée.", false, 0.7));
        var removed = Settings.Current.RemovedApps;
        if (removed.Count > 0)
        {
            Host.Children.Add(new TextBlock { Text = "Supprimées par cette application", Style = (Style)Application.Current.Resources["SubtitleTextBlockStyle"], Margin = new Thickness(0, 14, 0, 0) });
            foreach (var (name, pfn) in removed.ToList()) Host.Children.Add(Row(name, "Peut être restaurée", "Restaurer", async () => await Restore(name, pfn)));
        }
    }

    UIElement Row(string title, string sub, string action, Func<Task> click)
    {
        var left = new StackPanel { Spacing = 2 };
        left.Children.Add(Ui.Text(title, true));
        left.Children.Add(Ui.Text(sub, false, 0.7));
        var btn = new Button { Content = action, VerticalAlignment = VerticalAlignment.Center };
        btn.Click += async (_, _) => { btn.IsEnabled = false; await click(); btn.IsEnabled = true; };
        var g = new Grid { ColumnSpacing = 16 };
        g.ColumnDefinitions.Add(new ColumnDefinition());
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        g.Children.Add(left);
        Grid.SetColumn(btn, 1);
        g.Children.Add(btn);
        return Ui.Card(g);
    }

    async Task Remove(AppRow a)
    {
        if (!await Ui.Ask(XamlRoot, "Supprimer « " + a.Friendly + " »", a.Desc + "\n\nVous pourrez la restaurer depuis cette page.")) return;
        Busy.IsActive = true;
        var (ok, err) = await Task.Run(() => Apps.Remove(a.Name));
        Busy.IsActive = false;
        if (ok) { Settings.Current.RemovedApps[a.Name] = a.Pfn; Settings.Current.Save(); Notify($"« {a.Friendly} » supprimée.", InfoBarSeverity.Success); await Reload(); }
        else Notify($"Suppression impossible : {err}", InfoBarSeverity.Error);
    }

    async Task Restore(string name, string pfn)
    {
        Busy.IsActive = true;
        var r = await Task.Run(() => Apps.Restore(name, pfn));
        Busy.IsActive = false;
        if (r == "fail") { Notify("Restauration impossible. Cherchez l'application dans le Microsoft Store.", InfoBarSeverity.Error); return; }
        Settings.Current.RemovedApps.Remove(name); Settings.Current.Save();
        Notify(r == "restored" ? "Application restaurée." : "Le Microsoft Store s'ouvre pour la réinstaller.", InfoBarSeverity.Success);
        await Reload();
    }
}
