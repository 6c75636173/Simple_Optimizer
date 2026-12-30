using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer;

public static class Ui
{
    /// <summary>Boîte de confirmation (true si l'utilisateur valide) ou simple message.</summary>
    public static async Task<bool> Ask(XamlRoot root, string title, string text, bool confirm = true)
    {
        var d = new ContentDialog
        {
            Title = title, XamlRoot = root, DefaultButton = ContentDialogButton.Close,
            Content = new ScrollViewer { MaxHeight = 360, Content = new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap } },
            PrimaryButtonText = confirm ? "Confirmer" : "OK", CloseButtonText = confirm ? "Annuler" : ""
        };
        return await d.ShowAsync() == ContentDialogResult.Primary;
    }

    public static TextBlock Text(string t, bool bold = false, double opacity = 1, bool wrap = true) =>
        new() { Text = t, FontWeight = bold ? Microsoft.UI.Text.FontWeights.SemiBold : Microsoft.UI.Text.FontWeights.Normal, Opacity = opacity, TextWrapping = wrap ? TextWrapping.Wrap : TextWrapping.NoWrap };

    public static Border Card(UIElement child) =>
        new() { Style = (Style)Application.Current.Resources["GlassCard"], Padding = new Thickness(16), Child = child };

    public static Microsoft.UI.Xaml.Media.SolidColorBrush SevBrush(string sev) => new(sev switch
    {
        "bad" => Windows.UI.Color.FromArgb(255, 255, 69, 58),
        "warn" => Windows.UI.Color.FromArgb(255, 255, 159, 10),
        _ => Windows.UI.Color.FromArgb(255, 48, 209, 88)
    });

    /// <summary>Texte coloré selon la gravité (ok = vert, warn = orange, bad = rouge).</summary>
    public static TextBlock Colored(string t, string sev, bool bold = false)
    {
        var tb = Text(t, bold);
        tb.Foreground = SevBrush(sev);
        return tb;
    }

    /// <summary>Courbe : x entre 0 (gauche) et 1 (droite), y entre 0 et yMax.</summary>
    public static void Plot(Canvas c, List<(double X, double Y)> pts, double yMax)
    {
        c.Children.Clear();
        double w = c.ActualWidth, h = c.Height;
        if (w < 10 || pts.Count < 2) return;
        var line = new Microsoft.UI.Xaml.Shapes.Polyline
        {
            Stroke = (Microsoft.UI.Xaml.Media.Brush)Application.Current.Resources["AccentFillColorDefaultBrush"],
            StrokeThickness = 2.5, StrokeLineJoin = Microsoft.UI.Xaml.Media.PenLineJoin.Round
        };
        foreach (var (x, y) in pts.Where(p => p.X is >= 0 and <= 1))
            line.Points.Add(new Windows.Foundation.Point(w * x, h - Math.Clamp(y / yMax, 0, 1) * h));
        c.Children.Add(line);
    }
}
