using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class SettingsPage : Page
{
    bool _loading = true;

    public SettingsPage()
    {
        InitializeComponent();
        Select(ThemeBox, Settings.Current.Theme);
        Select(BackdropBox, Settings.Current.Backdrop);
        RepoBox.Text = Settings.Current.UpdateRepo;
        VersionText.Text = "Version installée : " + Updater.Current.ToString(3);
        TraySwitch.IsOn = Settings.Current.CloseToTray;
        StartupSwitch.IsOn = Startup.Enabled();
        MaterialText.Text = "Matière active : " + MainWindow.ActiveMaterial;
        _loading = false;
    }

    static void Select(ComboBox box, string tag) =>
        box.SelectedItem = box.Items.Cast<ComboBoxItem>().FirstOrDefault(i => (string)i.Tag == tag) ?? box.Items[0];

    void Appearance_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (_loading) return;
        Settings.Current.Theme = (string)((ComboBoxItem)ThemeBox.SelectedItem).Tag;
        Settings.Current.Backdrop = (string)((ComboBoxItem)BackdropBox.SelectedItem).Tag;
        Settings.Current.Save();
        App.Window.ApplyAppearance();
        MaterialText.Text = "Matière active : " + MainWindow.ActiveMaterial;
    }

    void Startup_Toggled(object sender, RoutedEventArgs e)
    {
        if (_loading) return;
        bool want = StartupSwitch.IsOn;
        if (Startup.Set(want)) { StartupMsg.Text = ""; return; }
        StartupMsg.Text = "Impossible de modifier la tâche de démarrage.";
        _loading = true; StartupSwitch.IsOn = !want; _loading = false;
    }

    void Tray_Toggled(object sender, RoutedEventArgs e)
    {
        if (_loading) return;
        Settings.Current.CloseToTray = TraySwitch.IsOn; Settings.Current.Save();
    }

    void Repo_Changed(object sender, TextChangedEventArgs e)
    {
        if (_loading) return;
        Settings.Current.UpdateRepo = RepoBox.Text.Trim(); Settings.Current.Save();
    }

    async void Update_Click(object sender, RoutedEventArgs e)
    {
        string repo = Settings.Current.UpdateRepo;
        if (!repo.Contains('/')) { UpdateMsg.Text = "Indiquez le dépôt sous la forme propriétaire/nom."; return; }
        UpdateMsg.Text = "Vérification…";
        try
        {
            var (newer, tag, url) = await Updater.CheckAsync(repo);
            UpdateMsg.Text = newer ? $"Version {tag} disponible." : "Vous avez la dernière version.";
            if (newer && await Ui.Ask(XamlRoot, "Mise à jour disponible", $"La version {tag} est disponible. Ouvrir la page de téléchargement ?"))
                System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(url) { UseShellExecute = true });
        }
        catch (Exception ex) { UpdateMsg.Text = "Vérification impossible : " + ex.Message; }
    }
}
