using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class HistoryPage : Page
{
    public HistoryPage()
    {
        InitializeComponent();
        Range.SelectedIndex = 1;
        Loaded += (_, _) => Refresh();
    }

    TimeSpan Span => TimeSpan.FromHours(int.Parse((string)((ComboBoxItem)Range.SelectedItem).Tag));

    void Range_Changed(object sender, SelectionChangedEventArgs e) { if (IsLoaded) Refresh(); }
    void Chart_SizeChanged(object sender, SizeChangedEventArgs e) { if (IsLoaded) Refresh(); }

    void Refresh()
    {
        var span = Span;
        var data = History.Since(span);
        Summary.Text = data.Count == 0 ? "Pas encore de mesure : une par minute est enregistrée tant que l'application tourne." : $"{data.Count} mesure(s)";
        double X(Sample s) => 1 - (DateTimeOffset.UtcNow.ToUnixTimeSeconds() - s.T) / span.TotalSeconds;
        Ui.Plot(RamChart, data.Select(s => (X(s), s.Ram)).ToList(), 100);
        Ui.Plot(CpuChart, data.Select(s => (X(s), s.Cpu)).ToList(), 100);
        RamStats.Text = data.Count == 0 ? "" : $"Moyenne {data.Average(s => s.Ram):0} % · maximum {data.Max(s => s.Ram):0} %";
        CpuStats.Text = data.Count == 0 ? "" : $"Moyenne {data.Average(s => s.Cpu):0} % · maximum {data.Max(s => s.Cpu):0} %";

        Host.Children.Clear();
        var peaks = History.Peaks(span);
        var box = new StackPanel { Spacing = 10 };
        box.Children.Add(Ui.Text("Plus hauts pics de mémoire", true));
        foreach (var p in peaks)
        {
            string when = DateTimeOffset.FromUnixTimeSeconds(p.T).ToLocalTime().ToString("dd/MM HH:mm");
            string who = p.Top == "" ? "" : $" · le plus gros programme : {p.Top} ({Fmt.Size(p.TopRam)})";
            var row = new StackPanel { Spacing = 1 };
            row.Children.Add(Ui.Text($"{when} · {p.Ram:0} %{who}", true));
            if (History.BrowserTips.TryGetValue(p.Top, out var tip)) row.Children.Add(Ui.Text(History.Browsers[p.Top] + " : " + tip, false, 0.65));
            box.Children.Add(row);
        }
        if (peaks.Count == 0) box.Children.Add(Ui.Text("Aucun pic enregistré sur cette période.", false, 0.7));
        Host.Children.Add(Ui.Card(box));
    }
}
