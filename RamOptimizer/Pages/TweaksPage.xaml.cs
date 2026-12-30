using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class TweaksPage : Page
{
    readonly List<Tweak> _all;
    bool _loading = true;
    string Profile => Settings.Current.Profile;

    public TweaksPage()
    {
        InitializeComponent();
        try { _all = Tweak.LoadAll(); } catch { _all = new(); }
        ProfileBox.SelectedIndex = Profile == "dev" ? 1 : 0;
        Loaded += async (_, _) => { _loading = false; await Build(); };
    }

    void Notify(string text, InfoBarSeverity sev = InfoBarSeverity.Informational)
    {
        Info.Severity = sev; Info.Message = text; Info.IsOpen = true;
    }

    async Task Build()
    {
        Busy.IsActive = true;
        var visible = _all.Where(t => t.Visible(Profile)).ToList();
        var states = await Task.Run(() => visible.Select(t => (t, t.State())).ToList());
        Host.Children.Clear();
        _loading = true;
        foreach (var grp in states.GroupBy(s => s.t.Cat))
        {
            Host.Children.Add(new TextBlock { Text = grp.Key, Style = (Style)Application.Current.Resources["SubtitleTextBlockStyle"], Margin = new Thickness(0, 14, 0, 2) });
            foreach (var (t, st) in grp) Host.Children.Add(Row(t, st));
        }
        _loading = false;
        Busy.IsActive = false;
    }

    UIElement Row(Tweak t, bool? state)
    {
        var left = new StackPanel { Spacing = 4 };
        left.Children.Add(Ui.Text(t.Name, true));
        string badge = t.RiskText + (t.Recommended(Profile) ? " · Recommandé" : "") + (t.Reboot ? " · Redémarrage" : "");
        left.Children.Add(Ui.Text(badge, false, 0.6));
        left.Children.Add(Ui.Text(t.What, false, 0.85));
        var details = new StackPanel { Spacing = 4, Margin = new Thickness(0, 4, 0, 0) };
        details.Children.Add(Ui.Text("Ce que vous gagnez : " + t.Win));
        details.Children.Add(Ui.Text("Ce que vous perdez : " + t.Lose, false, 0.85));
        if (t.HasBackup) left.Children.Add(Ui.Text("Valeurs d'origine mémorisées : « annuler » rétablit exactement l'état d'avant.", false, 0.6));
        left.Children.Add(new Expander { Header = "Détails", Content = details, HorizontalAlignment = HorizontalAlignment.Stretch });

        FrameworkElement right;
        if (state == null)
        {
            var apply = new Button { Content = "Appliquer", IsEnabled = t.CmdOn != null };
            var undo = new Button { Content = "Annuler", IsEnabled = t.CmdOff != null };
            apply.Click += async (_, _) => await Execute(t, true, null);
            undo.Click += async (_, _) => await Execute(t, false, null);
            right = new StackPanel { Spacing = 6, VerticalAlignment = VerticalAlignment.Center, Children = { apply, undo } };
        }
        else
        {
            var sw = new ToggleSwitch { IsOn = state.Value, OnContent = "", OffContent = "", MinWidth = 0, VerticalAlignment = VerticalAlignment.Center };
            sw.Toggled += async (_, _) => { if (!_loading) await Execute(t, sw.IsOn, sw); };
            right = sw;
        }
        var g = new Grid { ColumnSpacing = 16 };
        g.ColumnDefinitions.Add(new ColumnDefinition());
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        g.Children.Add(left);
        Grid.SetColumn(right, 1);
        g.Children.Add(right);
        return Ui.Card(g);
    }

    async Task Execute(Tweak t, bool apply, ToggleSwitch? sw)
    {
        Busy.IsActive = true;
        string? error = null;
        await Task.Run(() => { try { if (apply) t.Apply(); else t.Revert(); } catch (Exception e) { error = e.Message; } });
        Busy.IsActive = false;
        if (error != null)
        {
            Notify($"« {t.Name} » : {error}", InfoBarSeverity.Error);
            if (sw != null) { _loading = true; sw.IsOn = !apply; _loading = false; }
            return;
        }
        var now = await Task.Run(t.State);
        if (now != null && now != apply) Notify($"« {t.Name} » : Windows n'a pas gardé la valeur. Un autre programme ou une stratégie de groupe peut l'imposer.", InfoBarSeverity.Warning);
        else Notify((apply ? "Appliqué" : "Annulé") + " : " + t.Name + (t.Reboot ? ". Redémarrez le PC pour terminer." : t.Explorer ? ". Redémarrez l'Explorateur pour terminer." : "."), InfoBarSeverity.Success);
    }

    async void Profile_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (_loading) return;
        Settings.Current.Profile = ProfileBox.SelectedIndex == 1 ? "dev" : "user";
        Settings.Current.Save();
        await Build();
    }

    async void Recommended_Click(object sender, RoutedEventArgs e)
    {
        var todo = _all.Where(t => t.Visible(Profile) && t.Recommended(Profile) && t.State() == false).ToList();
        if (todo.Count == 0) { Notify("Tous les réglages recommandés sont déjà appliqués."); return; }
        string list = string.Join("\n", todo.Select(t => "• " + t.Name));
        if (!await Ui.Ask(XamlRoot, "Appliquer les recommandés", $"{todo.Count} réglage(s) vont être appliqués. Un point de restauration est conseillé avant.\n\n{list}")) return;
        Busy.IsActive = true;
        var errors = new List<string>();
        await Task.Run(() => { foreach (var t in todo) { try { t.Apply(); } catch (Exception ex) { errors.Add(t.Name + " : " + ex.Message); } } });
        await Build();
        Notify(errors.Count == 0 ? $"{todo.Count} réglage(s) appliqué(s). Certains demandent un redémarrage."
                                 : "Terminé avec erreurs : " + string.Join(" ; ", errors),
               errors.Count == 0 ? InfoBarSeverity.Success : InfoBarSeverity.Warning);
    }

    async void RestoreAll_Click(object sender, RoutedEventArgs e)
    {
        var todo = _all.Where(t => t.HasBackup).ToList();
        if (todo.Count == 0) { Notify("Aucun réglage à remettre : aucune valeur d'origine n'est mémorisée."); return; }
        if (!await Ui.Ask(XamlRoot, "Tout remettre comme avant",
            $"{todo.Count} réglage(s) retrouveront exactement leur état d'origine :\n\n" + string.Join("\n", todo.Select(t => "• " + t.Name)))) return;
        Busy.IsActive = true;
        var errors = new List<string>();
        await Task.Run(() => { foreach (var t in todo) { try { t.Revert(); } catch (Exception ex) { errors.Add(t.Name + " : " + ex.Message); } } });
        await Build();
        Notify(errors.Count == 0 ? "Tout est remis comme avant. Certains réglages demandent un redémarrage."
                                 : "Terminé avec erreurs : " + string.Join(" ; ", errors),
               errors.Count == 0 ? InfoBarSeverity.Success : InfoBarSeverity.Warning);
    }

    async void Restore_Click(object sender, RoutedEventArgs e)
    {
        Busy.IsActive = true;
        var (code, output) = await Task.Run(() => RamOptimizer.Run.Quiet(new[] { "powershell", "-NoProfile", "-Command",
            "Checkpoint-Computer -Description 'RAM Optimizer' -RestorePointType MODIFY_SETTINGS" }));
        Busy.IsActive = false;
        Notify(code == 0 ? "Point de restauration créé."
                         : "Création impossible : la protection du système est peut-être désactivée, ou un point a déjà été créé dans les dernières 24 h.",
               code == 0 ? InfoBarSeverity.Success : InfoBarSeverity.Warning);
    }

    async void Explorer_Click(object sender, RoutedEventArgs e)
    {
        await Task.Run(() => { RamOptimizer.Run.Quiet(new[] { "taskkill", "/f", "/im", "explorer.exe" }); System.Diagnostics.Process.Start("explorer.exe"); });
        Notify("Explorateur redémarré.", InfoBarSeverity.Success);
    }
}
