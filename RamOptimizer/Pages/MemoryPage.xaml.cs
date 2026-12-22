using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class MemoryPage : Page
{
    readonly DispatcherTimer _timer = new() { Interval = TimeSpan.FromSeconds(1) };

    public MemoryPage()
    {
        InitializeComponent();
        _timer.Tick += (_, _) => Refresh();
        Loaded += (_, _) => { Native.CpuPercent(); Refresh(); _timer.Start(); };
        Unloaded += (_, _) => _timer.Stop();
    }

    void Refresh()
    {
        var (total, avail) = Native.Memory();
        double ram = total == 0 ? 0 : 100.0 * (total - avail) / total, cpu = Native.CpuPercent();
        RamRing.Value = ram; RamPct.Text = $"{ram:0} %";
        RamDetail.Text = $"{Fmt.Size(total - avail)} utilisés sur {Fmt.Size(total)}";
        CpuRing.Value = cpu; CpuPct.Text = $"{cpu:0} %";
        CpuDetail.Text = $"{Environment.ProcessorCount} threads logiques";
    }

    async void Free_Click(object sender, RoutedEventArgs e)
    {
        FreeBtn.IsEnabled = false;
        FreeResult.Text = "En cours…";
        ulong before = Native.Memory().Available;
        await Task.Run(Native.TrimWorkingSets);
        await Task.Delay(600);
        ulong after = Native.Memory().Available;
        FreeResult.Text = after > before ? $"{Fmt.Size(after - before)} libérés" : "Rien de plus à libérer.";
        FreeBtn.IsEnabled = true;
    }
}
