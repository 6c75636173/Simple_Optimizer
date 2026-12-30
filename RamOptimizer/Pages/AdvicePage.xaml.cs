using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class AdvicePage : Page
{
    public AdvicePage() { InitializeComponent(); }

    async void Scan_Click(object sender, RoutedEventArgs e)
    {
        Busy.IsActive = true; Summary.Text = "Analyse en cours… (jusqu'à une minute)";
        var tips = await Task.Run(Advice.Build);
        Busy.IsActive = false; Summary.Text = $"{tips.Count} conseil(s)";
        Host.Children.Clear();
        foreach (var t in tips)
        {
            var left = new StackPanel { Spacing = 3 };
            left.Children.Add(Ui.Colored(t.Title, t.Sev, true));
            left.Children.Add(Ui.Text(t.Text, false, 0.85));
            var g = new Grid { ColumnSpacing = 16 };
            g.ColumnDefinitions.Add(new ColumnDefinition());
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            g.Children.Add(left);
            if (t.Page != "")
            {
                var go = new Button { Content = "Ouvrir", VerticalAlignment = VerticalAlignment.Center };
                string page = t.Page;
                go.Click += (_, _) => App.Window.GoTo(page);
                Grid.SetColumn(go, 1);
                g.Children.Add(go);
            }
            Host.Children.Add(Ui.Card(g));
        }
    }
}
