using Microsoft.UI;
using Microsoft.UI.Composition.SystemBackdrops;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using RamOptimizer.Pages;

namespace RamOptimizer;

public sealed partial class MainWindow : Window
{
    public MainWindow()
    {
        InitializeComponent();
        Title = "RAM Optimizer";
        AppWindow.SetIcon(Path.Combine(AppContext.BaseDirectory, "Assets", "app.ico"));
        AppWindow.Resize(new Windows.Graphics.SizeInt32(1180, 780));
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(AppTitleBar);
        AppWindow.TitleBar.ButtonBackgroundColor = Colors.Transparent;
        AppWindow.TitleBar.ButtonInactiveBackgroundColor = Colors.Transparent;
        ApplyAppearance();
        Tray.Init(this);
        Tray.OpenRequested += () => DispatcherQueue.TryEnqueue(ShowFromTray);
        Tray.QuitRequested += () => DispatcherQueue.TryEnqueue(Quit);
        Sensors.Alert += msg => { ShowAlert(msg); DispatcherQueue.TryEnqueue(() => Tray.Balloon("Température élevée", msg)); };
        PowerMonitor.Notice += msg => { ShowAlert(msg); DispatcherQueue.TryEnqueue(() => Tray.Balloon("Batterie", msg)); };
        AutoRam.Freed += msg => ShowAlert(msg, InfoBarSeverity.Informational);
        // la croix réduit dans la zone de notification : mesures, alertes et libération automatique continuent
        AppWindow.Closing += (_, a) =>
        {
            if (_quitting || !Settings.Current.CloseToTray) return;
            a.Cancel = true;
            AppWindow.Hide();
            if (!_hintShown) { _hintShown = true; Tray.Balloon("RAM Optimizer", "L'application reste active ici. Clic droit sur l'icône pour quitter."); }
        };
        Closed += (_, _) => { Tray.Remove(); Sensors.Stop(); AutoRam.Stop(); PowerMonitor.Stop(); History.Stop(); };
        Nav.SelectedItem = Nav.MenuItems.OfType<NavigationViewItem>().First();
    }

    bool _quitting, _hintShown;

    public void ShowFromTray()
    {
        AppWindow.Show();
        (AppWindow.Presenter as OverlappedPresenter)?.Restore();
        Activate();
    }

    void Quit() { _quitting = true; Tray.Remove(); Sensors.Stop(); AutoRam.Stop(); PowerMonitor.Stop(); History.Stop(); Application.Current.Exit(); }

    public static string ActiveMaterial { get; private set; } = "";

    /// <summary>Thème (clair, sombre, système) et matière de la fenêtre ; repli propre si la matière n'est pas prise en charge.</summary>
    public void ApplyAppearance()
    {
        var s = Settings.Current;
        if (Content is FrameworkElement root)
            root.RequestedTheme = s.Theme switch { "light" => ElementTheme.Light, "dark" => ElementTheme.Dark, _ => ElementTheme.Default };

        bool acrylic = DesktopAcrylicController.IsSupported(), mica = MicaController.IsSupported();
        SystemBackdrop? backdrop = null;
        string active = "Opaque (aucune matière)";
        if (s.Backdrop == "acrylic" && acrylic) { backdrop = new DesktopAcrylicBackdrop(); active = "Verre (acrylique)"; }
        else if (s.Backdrop != "none" && mica) { backdrop = new MicaBackdrop { Kind = MicaKind.BaseAlt }; active = "Mica"; }
        else if (s.Backdrop != "none" && acrylic) { backdrop = new DesktopAcrylicBackdrop(); active = "Verre (acrylique)"; }
        SystemBackdrop = backdrop;
        ActiveMaterial = active;
        Fallback.Visibility = backdrop == null ? Visibility.Visible : Visibility.Collapsed;
    }

    public void ShowAlert(string text, InfoBarSeverity severity = InfoBarSeverity.Warning)
    {
        DispatcherQueue.TryEnqueue(() => { AlertBar.Severity = severity; AlertBar.Message = text; AlertBar.IsOpen = true; });
    }

    /// <summary>Ouvre une page par son identifiant (utilisé par les conseils).</summary>
    public void GoTo(string tag)
    {
        var item = Nav.MenuItems.OfType<NavigationViewItem>().FirstOrDefault(i => (string)i.Tag == tag);
        if (item != null) Nav.SelectedItem = item;
    }

    void Nav_SelectionChanged(NavigationView sender, NavigationViewSelectionChangedEventArgs args)
    {
        Type page = args.IsSettingsSelected ? typeof(SettingsPage)
            : (args.SelectedItem as NavigationViewItem)?.Tag switch
            {
                "process" => typeof(ProcessPage), "temp" => typeof(TemperaturePage), "battery" => typeof(BatteryPage),
                "history" => typeof(HistoryPage), "disk" => typeof(DiskPage), "cleanup" => typeof(CleanupPage),
                "startup" => typeof(StartupPage), "apps" => typeof(AppsPage), "tweaks" => typeof(TweaksPage),
                "diagnostic" => typeof(DiagnosticPage), "advice" => typeof(AdvicePage), _ => typeof(MemoryPage)
            };
        if (PageFrame.CurrentSourcePageType != page) PageFrame.Navigate(page);
    }

}
