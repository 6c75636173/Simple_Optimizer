using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class DiagnosticPage : Page
{
    public DiagnosticPage() { InitializeComponent(); }

    async void Scan_Click(object sender, RoutedEventArgs e)
    {
        Busy.IsActive = true; Summary.Text = "Analyse des journaux Windows… (jusqu'à une minute)";
        var (ev, disks, smart) = await Task.Run(() => (Diagnostics.ScanEvents(30), Diagnostics.Disks(), Diagnostics.Smart()));
        Busy.IsActive = false; Summary.Text = "";
        Host.Children.Clear();

        var head = new StackPanel { Spacing = 4 };
        head.Children.Add(Ui.Colored($"Stabilité : {ev.Verdict}", ev.Sev, true));
        var counts = ev.Counts.Select(c => $"{c.Value} × {Diagnostics.Label(c.Key).ToLowerInvariant()}");
        head.Children.Add(Ui.Text(ev.Counts.Count == 0 ? "Aucun incident dans les journaux sur 30 jours." : string.Join(" · ", counts) + " sur 30 jours.", false, 0.8));
        if (ev.Apps.Count > 0) head.Children.Add(Ui.Text("Applications qui plantent le plus : " + string.Join(", ", ev.Apps.Select(a => $"{a.Name} ({a.N})")), false, 0.8));
        if (ev.Services.Count > 0) head.Children.Add(Ui.Text("Services plantés : " + string.Join(", ", ev.Services.Select(a => $"{a.Name} ({a.N})")), false, 0.8));
        Host.Children.Add(Ui.Card(head));

        foreach (var d in disks)
        {
            var p = new StackPanel { Spacing = 4 };
            p.Children.Add(Ui.Colored($"Disque {d.Mount} : {Fmt.Size(d.Free)} libres sur {Fmt.Size(d.Total)} ({d.FreePct:0} %)", d.Sev, true));
            p.Children.Add(new ProgressBar { Maximum = 100, Value = 100 - d.FreePct });
            Host.Children.Add(Ui.Card(p));
        }
        if (smart.Count == 0) Host.Children.Add(Ui.Card(Ui.Text("Santé SMART des disques : non disponible sur cet appareil.", false, 0.7)));
        foreach (var s in smart)
        {
            var p = new StackPanel { Spacing = 2 };
            p.Children.Add(Ui.Colored($"{s.Name} · {s.Media} · santé : {s.Health}", s.Sev, true));
            var info = new List<string> { Fmt.Size(s.Size) };
            if (s.Temp != null) info.Add($"{s.Temp:0} °C");
            if (s.Wear != null) info.Add($"usure {s.Wear:0} %");
            if (s.Hours != null) info.Add($"{s.Hours:0} h de fonctionnement");
            p.Children.Add(Ui.Text(string.Join(" · ", info), false, 0.7));
            if (s.Issues.Count > 0) p.Children.Add(Ui.Text("À surveiller : " + string.Join(", ", s.Issues)));
            Host.Children.Add(Ui.Card(p));
        }

        var list = new StackPanel { Spacing = 10 };
        list.Children.Add(Ui.Text("Derniers incidents", true));
        foreach (var r in ev.Rows.Take(60))
        {
            var row = new StackPanel { Spacing = 1 };
            row.Children.Add(Ui.Text($"{r.Time} · {r.Label}" + (r.Detail != "" ? " : " + r.Detail : ""), true));
            if (r.Tip != "") row.Children.Add(Ui.Text(r.Tip, false, 0.65));
            list.Children.Add(row);
        }
        if (ev.Rows.Count == 0) list.Children.Add(Ui.Text("Rien à signaler.", false, 0.7));
        Host.Children.Add(Ui.Card(list));
    }
}
