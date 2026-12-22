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
        Nav.SelectedItem = Nav.MenuItems[0];
    }

    /// <summary>Thème (clair, sombre, système) et matière de la fenêtre (Mica ou acrylique translucide).</summary>
    public void ApplyAppearance()
    {
        var s = Settings.Current;
        if (Content is FrameworkElement root)
            root.RequestedTheme = s.Theme switch { "light" => ElementTheme.Light, "dark" => ElementTheme.Dark, _ => ElementTheme.Default };
        SystemBackdrop = s.Backdrop == "acrylic"
            ? new DesktopAcrylicBackdrop()
            : new MicaBackdrop { Kind = MicaKind.BaseAlt };
    }

    void Nav_SelectionChanged(NavigationView sender, NavigationViewSelectionChangedEventArgs args)
    {
        Type page = args.IsSettingsSelected ? typeof(SettingsPage)
            : (args.SelectedItem as NavigationViewItem)?.Tag switch { "disk" => typeof(DiskPage), _ => typeof(MemoryPage) };
        if (PageFrame.CurrentSourcePageType != page) PageFrame.Navigate(page);
    }

}
