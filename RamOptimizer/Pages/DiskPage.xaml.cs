using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class DiskPage : Page
{
    bool _busy;

    public DiskPage()
    {
        InitializeComponent();
        foreach (var d in DriveInfo.GetDrives().Where(d => d.DriveType == DriveType.Fixed && d.IsReady)) Drives.Items.Add(d.Name);
        Drives.SelectedIndex = 0;
    }

    ListView Current => Tabs.SelectedIndex == 0 ? FilesList : DirsList;

    void SetBusy(bool on, string status)
    {
        _busy = on; Busy.IsActive = on; ScanBtn.IsEnabled = OptBtn.IsEnabled = !on; Status.Text = status;
    }

    async void Scan_Click(object sender, RoutedEventArgs e)
    {
        if (_busy || Drives.SelectedItem is not string root) return;
        SetBusy(true, "Analyse en cours… (plusieurs minutes possibles)");
        var progress = new Progress<int>(n => Status.Text = $"Analyse en cours… {n} fichiers lus");
        var (files, dirs) = await Task.Run(() => DiskTools.Scan(root, 200, progress, CancellationToken.None));
        FilesList.ItemsSource = files; DirsList.ItemsSource = dirs;
        SetBusy(false, "Analyse terminée.");
    }

    void Open_Click(object sender, RoutedEventArgs e)
    {
        if (Current.SelectedItem is DiskItem it) System.Diagnostics.Process.Start("explorer.exe", $"/select,\"{it.Path}\"");
    }

    async void Recycle_Click(object sender, RoutedEventArgs e)
    {
        var items = Current.SelectedItems.OfType<DiskItem>().ToList();
        if (_busy || items.Count == 0) return;
        if (!items.All(i => DiskTools.Deletable(i.Path)))
        {
            await Dialog("Refusé", "La sélection contient un élément système ou protégé.", false);
            return;
        }
        string names = string.Join("\n", items.Take(10).Select(i => i.Path));
        if (!await Dialog("Confirmer", $"Envoyer {items.Count} élément(s) à la corbeille ?\n\n{names}", true)) return;
        int done = 0;
        foreach (var i in items)
        {
            try { DiskTools.ToRecycleBin(i.Path); done++; } catch { }
        }
        Status.Text = $"{done} élément(s) envoyé(s) à la corbeille. Relancez l'analyse pour actualiser les tailles ; l'espace est libéré quand la corbeille est vidée.";
    }

    async void Optimize_Click(object sender, RoutedEventArgs e)
    {
        if (_busy || Drives.SelectedItem is not string drive) return;
        Log.Text = ""; Log.Visibility = Visibility.Visible;
        SetBusy(true, $"Optimisation de {drive.TrimEnd('\\')} en cours… Ne fermez pas l'application.");
        int code = await DiskTools.OptimizeAsync(drive, line => DispatcherQueue.TryEnqueue(() => { Log.Text += line + "\n"; Log.Select(Log.Text.Length, 0); }));
        SetBusy(false, code == 0 ? "Optimisation terminée." : $"Échec de defrag (code {code}).");
    }

    async Task<bool> Dialog(string title, string text, bool confirm)
    {
        var d = new ContentDialog
        {
            Title = title, Content = new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap }, XamlRoot = XamlRoot,
            PrimaryButtonText = confirm ? "Confirmer" : "OK", CloseButtonText = confirm ? "Annuler" : "",
            DefaultButton = ContentDialogButton.Close
        };
        return await d.ShowAsync() == ContentDialogResult.Primary;
    }
}
