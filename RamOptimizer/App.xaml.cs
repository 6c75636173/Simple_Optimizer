using Microsoft.UI.Xaml;

namespace RamOptimizer;

public partial class App : Application
{
    public static MainWindow Window { get; private set; } = null!;
    static Mutex? _mutex;

    public App() => InitializeComponent();

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        // Une seule instance : un second lancement réveille la première (par exemple cachée dans la zone de notification)
        var show = new EventWaitHandle(false, EventResetMode.AutoReset, "RamOptimizerWinUI.Show");
        _mutex = new Mutex(true, "RamOptimizerWinUI.Instance", out bool first);
        if (!first) { show.Set(); Exit(); return; }

        Window = new MainWindow();
        bool hidden = Environment.GetCommandLineArgs().Contains("--tray");
        if (!hidden) Window.Activate();
        Sensors.Start();
        AutoRam.Start();
        PowerMonitor.Start();
        History.Start();
        new Thread(() => { while (show.WaitOne()) Window.DispatcherQueue.TryEnqueue(Window.ShowFromTray); }) { IsBackground = true }.Start();
    }
}
