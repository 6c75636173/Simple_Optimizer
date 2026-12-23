using Microsoft.UI;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Shapes;
using Windows.Foundation;

namespace RamOptimizer.Pages;

public sealed partial class TemperaturePage : Page
{
    readonly DispatcherTimer _timer = new() { Interval = TimeSpan.FromSeconds(2) };
    bool _loading = true;

    public TemperaturePage()
    {
        InitializeComponent();
        var s = Settings.Current;
        AlertSwitch.IsOn = s.Alerts; CpuLimit.Value = s.CpuLimit; GpuLimit.Value = s.GpuLimit;
        _loading = false;
        _timer.Tick += (_, _) => Refresh();
        Loaded += (_, _) => { Refresh(); _timer.Start(); };
        Unloaded += (_, _) => _timer.Stop();
    }

    static Windows.UI.Color Color(byte r, byte g, byte b) => Windows.UI.Color.FromArgb(255, r, g, b);

    /// <summary>Vert sous le seuil moins 10 °C, orange ensuite, rouge au seuil.</summary>
    static (string Text, Windows.UI.Color Color) Status(double? t, int limit)
    {
        if (t == null) return ("Non disponible", Colors.Gray);
        if (t >= limit) return ("Trop chaud", Color(255, 69, 58));
        if (t >= limit - 10) return ("Chaud", Color(255, 159, 10));
        return ("Normal", Color(48, 209, 88));
    }

    void Show(TextBlock temp, TextBlock state, TextBlock name, ProgressBar bar, TextBlock detail, string hw, double? t, double? load, double? power, int limit)
    {
        var (text, color) = Status(t, limit);
        name.Text = hw;
        temp.Text = t == null ? "–" : $"{t:0} °C";
        temp.Foreground = new SolidColorBrush(t == null ? Colors.Gray : color);
        string use = load >= 80 ? " · en forte charge" : "";
        state.Text = text + use;
        state.Foreground = new SolidColorBrush(color);
        bar.Value = load ?? 0;
        detail.Text = (load == null ? "Charge : –" : $"Charge : {load:0} %") + (power == null ? "" : $" · {power:0.#} W");
    }

    void Refresh()
    {
        var r = Sensors.Latest;
        Problem.IsOpen = r.Error != null;
        if (r.Error != null) { Problem.Message = r.Error; Problem.Title = "Capteurs"; }
        var s = Settings.Current;
        Show(CpuTemp, CpuState, CpuName, CpuLoadBar, CpuDetail, r.CpuName, r.CpuTemp, r.CpuLoad, r.CpuPower, s.CpuLimit);
        Show(GpuTemp, GpuState, GpuName, GpuLoadBar, GpuDetail, r.GpuName == "" ? "Aucune carte graphique détectée" : r.GpuName, r.GpuTemp, r.GpuLoad, r.GpuPower, s.GpuLimit);
        Draw();
    }

    void Chart_SizeChanged(object sender, SizeChangedEventArgs e) => Draw();

    void Draw()
    {
        var h = Sensors.History();
        var s = Settings.Current;
        Plot(CpuChart, h.Select(x => x.Cpu).ToList(), s.CpuLimit);
        Plot(GpuChart, h.Select(x => x.Gpu).ToList(), s.GpuLimit);
    }

    /// <summary>Courbe des 3 dernières minutes (échelle 30 à 100 °C) avec le seuil d'alerte en pointillés.</summary>
    static void Plot(Canvas c, List<double?> values, int limit)
    {
        c.Children.Clear();
        double w = c.ActualWidth, hgt = c.Height;
        if (w < 10 || values.Count < 2) return;
        double Y(double v) => hgt - Math.Clamp((v - 30) / 70.0, 0, 1) * hgt;
        var accent = (Brush)Application.Current.Resources["AccentFillColorDefaultBrush"];
        var line = new Polyline { Stroke = accent, StrokeThickness = 2.5, StrokeLineJoin = PenLineJoin.Round };
        for (int i = 0; i < values.Count; i++)
            if (values[i] is double v) line.Points.Add(new Point(w * i / 89.0, Y(v)));
        c.Children.Add(line);
        c.Children.Add(new Line
        {
            X1 = 0, X2 = w, Y1 = Y(limit), Y2 = Y(limit), StrokeThickness = 1,
            Stroke = new SolidColorBrush(Color(255, 69, 58)), StrokeDashArray = new DoubleCollection { 4, 4 }, Opacity = 0.7
        });
    }

    void Alert_Toggled(object sender, RoutedEventArgs e)
    {
        if (_loading) return;
        Settings.Current.Alerts = AlertSwitch.IsOn; Settings.Current.Save();
    }

    void Limit_Changed(NumberBox sender, NumberBoxValueChangedEventArgs args)
    {
        if (_loading || double.IsNaN(sender.Value)) return;
        if (sender == CpuLimit) Settings.Current.CpuLimit = (int)sender.Value; else Settings.Current.GpuLimit = (int)sender.Value;
        Settings.Current.Save();
    }
}
