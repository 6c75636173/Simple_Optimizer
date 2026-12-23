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
}
