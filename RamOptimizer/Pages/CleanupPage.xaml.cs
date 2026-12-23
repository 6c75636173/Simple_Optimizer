using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class CleanupPage : Page
{
    readonly Dictionary<string, (CheckBox Box, TextBlock Size)> _rows = new();
    bool _busy;

    public CleanupPage()
    {
        InitializeComponent();
        foreach (var it in Cleanup.Items)
        {
            var box = new CheckBox { IsChecked = it.Default, Content = it.Name, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold };
            var size = new TextBlock { Text = "–", VerticalAlignment = VerticalAlignment.Center, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold };
            var left = new StackPanel { Spacing = 2 };
            left.Children.Add(box);
            left.Children.Add(Ui.Text((it.Risk == "safe" ? "Sûr" : "Modéré") + " · " + it.Desc, false, 0.7));
            var g = new Grid { ColumnSpacing = 16 };
            g.ColumnDefinitions.Add(new ColumnDefinition());
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(110) });
            g.Children.Add(left);
            Grid.SetColumn(size, 1);
            g.Children.Add(size);
            Host.Children.Add(Ui.Card(g));
            _rows[it.Id] = (box, size);
        }
    }

    void Notify(string text, InfoBarSeverity sev = InfoBarSeverity.Informational) { Info.Severity = sev; Info.Message = text; Info.IsOpen = true; }

    async void Scan_Click(object sender, RoutedEventArgs e)
    {
        if (_busy) return;
        _busy = true; Busy.IsActive = true; Total.Text = "Analyse…";
        var sizes = await Task.Run(() => Cleanup.Items.ToDictionary(i => i.Id, i => { try { return Cleanup.Scan(i); } catch { return 0L; } }));
        foreach (var (id, size) in sizes) _rows[id].Size.Text = Fmt.Size(size);
        long sel = Cleanup.Items.Where(i => _rows[i.Id].Box.IsChecked == true).Sum(i => sizes[i.Id]);
        Total.Text = $"Sélection : {Fmt.Size(sel)}";
        _busy = false; Busy.IsActive = false;
    }

    async void Clean_Click(object sender, RoutedEventArgs e)
    {
        if (_busy) return;
        var chosen = Cleanup.Items.Where(i => _rows[i.Id].Box.IsChecked == true).ToList();
        if (chosen.Count == 0) { Notify("Cochez au moins un élément."); return; }
        string warn = chosen.Any(i => i.Id == "recycle") ? "\n\nLe vidage de la corbeille est irréversible." : "";
        if (!await Ui.Ask(XamlRoot, "Nettoyer", "Supprimer les fichiers de :\n" + string.Join("\n", chosen.Select(i => "• " + i.Name)) + warn)) return;
        _busy = true; Busy.IsActive = true; Total.Text = "Nettoyage en cours…";
        long freed = 0;
        await Task.Run(() => { foreach (var i in chosen) { try { freed += Cleanup.Clean(i); } catch { } } });
        _busy = false; Busy.IsActive = false;
        Total.Text = "";
        Notify($"{Fmt.Size(freed)} libérés.", InfoBarSeverity.Success);
        Scan_Click(sender, e);
    }
}
