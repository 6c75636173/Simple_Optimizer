using LibreHardwareMonitor.Hardware;

namespace RamOptimizer;

public sealed record Reading(string? Error, string CpuName, double? CpuTemp, double? CpuLoad, double? CpuPower,
                             string GpuName, double? GpuTemp, double? GpuLoad, double? GpuPower)
{
    public static readonly Reading Empty = new("Initialisation des capteurs…", "", null, null, null, "", null, null, null);
}

/// <summary>Températures et charge du processeur et de la carte graphique (LibreHardwareMonitor).</summary>
public static class Sensors
{
    static Computer? _pc;
    static Thread? _thread;
    static volatile bool _stop;
    static int _cpuHot, _gpuHot;
    static DateTime _cpuAlert = DateTime.MinValue, _gpuAlert = DateTime.MinValue;
    static readonly object Lock = new();
    static readonly List<(DateTime At, double? Cpu, double? Gpu)> _history = new();

    public static Reading Latest { get; private set; } = Reading.Empty;
    public static event Action<string>? Alert;

    public static List<(DateTime At, double? Cpu, double? Gpu)> History()
    {
        lock (Lock) return _history.ToList();
    }

    public static void Start()
    {
        if (_thread != null) return;
        _thread = new Thread(Loop) { IsBackground = true, Name = "sensors" };
        _thread.Start();
    }

    public static void Stop()
    {
        _stop = true;
        try { _pc?.Close(); } catch { }
    }

    static void Loop()
    {
        try { _pc = new Computer { IsCpuEnabled = true, IsGpuEnabled = true }; _pc.Open(); }
        catch (Exception e)
        {
            Latest = Reading.Empty with { Error = "Capteurs indisponibles : " + e.Message };
            return;
        }
        while (!_stop)
        {
            try { Poll(); }
            catch (Exception e) { Latest = Reading.Empty with { Error = "Lecture impossible : " + e.Message }; }
            Thread.Sleep(2000);
        }
    }

    static IEnumerable<ISensor> AllSensors(IHardware hw)
    {
        hw.Update();
        foreach (var s in hw.Sensors) yield return s;
        foreach (var sub in hw.SubHardware)
            foreach (var s in AllSensors(sub)) yield return s;
    }

    static double? Pick(List<ISensor> all, SensorType type, params string[] preferred)
    {
        var list = all.Where(s => s.SensorType == type && s.Value.HasValue).ToList();
        foreach (var p in preferred)
        {
            var hit = list.FirstOrDefault(s => s.Name.Contains(p, StringComparison.OrdinalIgnoreCase));
            if (hit != null) return hit.Value!.Value;
        }
        return type == SensorType.Temperature && list.Count > 0 ? list.Max(s => (double)s.Value!.Value) : null;
    }

    static void Poll()
    {
        var hws = _pc!.Hardware.ToList();
        var cpu = hws.FirstOrDefault(h => h.HardwareType == HardwareType.Cpu);
        var gpu = hws.FirstOrDefault(h => h.HardwareType is HardwareType.GpuNvidia or HardwareType.GpuAmd)
                  ?? hws.FirstOrDefault(h => h.HardwareType == HardwareType.GpuIntel);
        var cs = cpu == null ? new List<ISensor>() : AllSensors(cpu).ToList();
        var gs = gpu == null ? new List<ISensor>() : AllSensors(gpu).ToList();

        double? cT = Pick(cs, SensorType.Temperature, "Package", "Tctl", "Tdie", "Core Max", "Average");
        double? gT = Pick(gs, SensorType.Temperature, "GPU Core", "Core");
        var r = new Reading(null, cpu?.Name ?? "", cT, Pick(cs, SensorType.Load, "CPU Total"), Pick(cs, SensorType.Power, "Package"),
                            gpu?.Name ?? "", gT, Pick(gs, SensorType.Load, "GPU Core", "D3D 3D"), Pick(gs, SensorType.Power, "Package", "GPU Power"));
        if (cT == null && gT == null)
            r = r with { Error = "Aucune sonde de température détectée. Le pilote de lecture est peut-être bloqué par Windows ou le matériel n'est pas pris en charge." };
        Latest = r;

        lock (Lock)
        {
            _history.Add((DateTime.Now, cT, gT));
            if (_history.Count > 90) _history.RemoveAt(0);
        }
        Check(cT, Settings.Current.CpuLimit, "Le processeur", ref _cpuHot, ref _cpuAlert);
        Check(gT, Settings.Current.GpuLimit, "La carte graphique", ref _gpuHot, ref _gpuAlert);
    }

    static void Check(double? t, int limit, string who, ref int hot, ref DateTime last)
    {
        if (!Settings.Current.Alerts || t == null || t < limit) { hot = 0; return; }
        if (++hot < 2 || (DateTime.Now - last).TotalMinutes < 5) return;
        last = DateTime.Now;
        Alert?.Invoke($"{who} est à {t:0} °C (seuil : {limit} °C). Vérifiez la ventilation et évitez de poser le portable sur un lit ou un tissu.");
    }
}
