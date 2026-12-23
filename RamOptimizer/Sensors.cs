using System.Globalization;
using System.Text.RegularExpressions;
using LibreHardwareMonitor.Hardware;

namespace RamOptimizer;

public sealed record GpuReading(string Name, bool Discrete, double? Temp, double? Load, double? Power);

public sealed record Reading(string? Error, string CpuName, double? CpuTemp, double? CpuLoad, double? CpuPower, List<GpuReading> Gpus)
{
    public static readonly Reading Empty = new("Initialisation des capteurs…", "", null, null, null, new());

    /// <summary>La carte dédiée si elle existe, sinon la seule carte détectée.</summary>
    public GpuReading? Main => Gpus.FirstOrDefault(g => g.Discrete) ?? Gpus.FirstOrDefault();
    public IEnumerable<GpuReading> Others => Gpus.Where(g => !ReferenceEquals(g, Main));
}

/// <summary>Températures et charge du processeur et des cartes graphiques (LibreHardwareMonitor, nvidia-smi en secours).</summary>
public static class Sensors
{
    static Computer? _pc;
    static Thread? _thread;
    static volatile bool _stop;
    static int _cpuHot, _gpuHot, _tick;
    static bool _smiMissing;
    static List<GpuReading> _smiLast = new();
    static DateTime _cpuAlert = DateTime.MinValue, _gpuAlert = DateTime.MinValue;
    static readonly object Lock = new();
    static readonly List<(DateTime At, double? Cpu, double? Gpu)> _history = new();

    public static Reading Latest { get; private set; } = Reading.Empty;
    public static event Action<string>? Alert;

    /// <summary>Mesure toutes les 2 s quand la page Température est ouverte, toutes les 10 s sinon.</summary>
    public static volatile bool Fast;

    /// <summary>Le pilote PawnIO lit la température du processeur (Intel et AMD récents).</summary>
    public static bool PawnIoInstalled => Reg.Get("HKLM", @"SYSTEM\CurrentControlSet\Services\PawnIO", "Start") != null;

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
            for (int waited = 0; waited < (Fast ? 2000 : 10000) && !_stop; waited += 250) Thread.Sleep(250);
        }
    }

    static IEnumerable<ISensor> AllSensors(IHardware hw)
    {
        hw.Update();
        foreach (var s in hw.Sensors) yield return s;
        foreach (var sub in hw.SubHardware)
            foreach (var s in AllSensors(sub)) yield return s;
    }

    /// <summary>Première valeur valable ; les 0 sont ignorés (capteur illisible, pas une vraie mesure).</summary>
    static double? Pick(List<ISensor> all, SensorType type, params string[] preferred)
    {
        var list = all.Where(s => s.SensorType == type && s.Value is > 0).ToList();
        foreach (var p in preferred)
        {
            var hit = list.FirstOrDefault(s => s.Name.Contains(p, StringComparison.OrdinalIgnoreCase));
            if (hit != null) return hit.Value!.Value;
        }
        return type == SensorType.Temperature && list.Count > 0 ? list.Max(s => (double)s.Value!.Value) : null;
    }

    static readonly Regex Integrated = new(@"Radeon\(TM\)\s*\d{3}M|Radeon(\(TM\))? Graphics|Vega|Intel\(R\)\s*(UHD|Iris|HD|Graphics)", RegexOptions.IgnoreCase);

    static bool IsDiscrete(IHardware h) => h.HardwareType == HardwareType.GpuNvidia || !Integrated.IsMatch(h.Name);

    /// <summary>nvidia-smi est livré avec le pilote NVIDIA : utile quand la carte n'est pas vue par la bibliothèque.</summary>
    static List<GpuReading> NvidiaSmi()
    {
        var list = new List<GpuReading>();
        if (_smiMissing) return list;
        try
        {
            var (code, output) = Run.Quiet(new[] { "nvidia-smi", "--query-gpu=name,temperature.gpu,utilization.gpu,power.draw", "--format=csv,noheader,nounits" });
            if (code != 0) return list;
            foreach (var line in output.Split('\n', StringSplitOptions.RemoveEmptyEntries))
            {
                var p = line.Split(',').Select(x => x.Trim()).ToArray();
                if (p.Length < 4) continue;
                double? D(string s) => double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out var v) && v > 0 ? v : null;
                list.Add(new GpuReading(p[0], true, D(p[1]), D(p[2]) ?? 0, D(p[3])));
            }
        }
        catch { _smiMissing = true; }
        return list;
    }

    static void Poll()
    {
        var hws = _pc!.Hardware.ToList();
        var cpu = hws.FirstOrDefault(h => h.HardwareType == HardwareType.Cpu);
        var cs = cpu == null ? new List<ISensor>() : AllSensors(cpu).ToList();

        var gpus = new List<GpuReading>();
        foreach (var g in hws.Where(h => h.HardwareType is HardwareType.GpuNvidia or HardwareType.GpuAmd or HardwareType.GpuIntel))
        {
            var gs = AllSensors(g).ToList();
            gpus.Add(new GpuReading(g.Name, IsDiscrete(g), Pick(gs, SensorType.Temperature, "GPU Core", "Core"),
                Pick(gs, SensorType.Load, "GPU Core", "D3D 3D"), Pick(gs, SensorType.Power, "Package", "GPU Power")));
        }
        // La carte NVIDIA n'est pas vue par la bibliothèque : on interroge le pilote NVIDIA (toutes les 3 mesures en arrière-plan,
        // pour ne pas réveiller la carte en permanence sur batterie).
        if (!hws.Any(h => h.HardwareType == HardwareType.GpuNvidia))
        {
            if (Fast || _tick++ % 3 == 0) _smiLast = NvidiaSmi();
            gpus.AddRange(_smiLast);
        }

        double? cT = Pick(cs, SensorType.Temperature, "Package", "Tctl", "Tdie", "Core Max", "Average");
        var r = new Reading(null, cpu?.Name ?? "", cT, Pick(cs, SensorType.Load, "CPU Total"), Pick(cs, SensorType.Power, "Package"), gpus);
        Latest = r;

        double? gT = r.Main?.Temp;
        lock (Lock)
        {
            _history.Add((DateTime.Now, cT, gT));
            _history.RemoveAll(h => (DateTime.Now - h.At).TotalSeconds > 300);
        }
        Check(cT, Settings.Current.CpuLimit, "Le processeur", ref _cpuHot, ref _cpuAlert);
        Check(gpus.Max(g => g.Temp), Settings.Current.GpuLimit, "La carte graphique", ref _gpuHot, ref _gpuAlert);
    }

    static void Check(double? t, int limit, string who, ref int hot, ref DateTime last)
    {
        if (!Settings.Current.Alerts || t == null || t < limit) { hot = 0; return; }
        if (++hot < 2 || (DateTime.Now - last).TotalMinutes < 5) return;
        last = DateTime.Now;
        Alert?.Invoke($"{who} est à {t:0} °C (seuil : {limit} °C). Vérifiez la ventilation et évitez de poser le portable sur un lit ou un tissu.");
    }
}
