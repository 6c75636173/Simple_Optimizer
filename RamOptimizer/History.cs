using System.Text.Json;

namespace RamOptimizer;

public sealed class Sample
{
    public long T { get; set; }          // secondes Unix
    public double Ram { get; set; }
    public double Cpu { get; set; }
    public string Top { get; set; } = "";  // plus gros programme au moment de la mesure
    public long TopRam { get; set; }
}

/// <summary>Une mesure par minute (mémoire, processeur, plus gros programme), gardée 24 h dans %APPDATA%\RamOptimizer\history_winui.json.</summary>
public static class History
{
    static readonly string PathFile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "RamOptimizer", "history_winui.json");
    static readonly object Lock = new();
    static List<Sample> _all = Load();
    static Timer? _timer;
    static int _n;
    static readonly Native.CpuMeter Meter = new();

    public static readonly Dictionary<string, string> Browsers = new()
    {
        ["opera.exe"] = "Opera / Opera GX", ["chrome.exe"] = "Chrome", ["msedge.exe"] = "Edge",
        ["firefox.exe"] = "Firefox", ["brave.exe"] = "Brave", ["vivaldi.exe"] = "Vivaldi"
    };
    public static readonly Dictionary<string, string> BrowserTips = new()
    {
        ["opera.exe"] = "Dans Opera GX, ouvrez GX Control et activez le « Limiteur de RAM » ainsi que « Hot Tabs Killer ». Fermez aussi les onglets inutilisés.",
        ["chrome.exe"] = "Activez « Économiseur de mémoire » (Paramètres > Performances) et fermez les onglets inutiles.",
        ["msedge.exe"] = "Activez « Onglets en veille » (Paramètres > Système et performances) et fermez les onglets inutiles.",
        ["firefox.exe"] = "Fermez les onglets inutiles ; Firefox décharge automatiquement les anciens onglets quand la RAM manque.",
        ["brave.exe"] = "Fermez les onglets inutiles et désactivez les extensions que vous n'utilisez pas.",
        ["vivaldi.exe"] = "Fermez les onglets inutiles ou utilisez « Mettre les onglets en veille »."
    };

    static List<Sample> Load()
    {
        try
        {
            long cut = DateTimeOffset.UtcNow.AddHours(-24).ToUnixTimeSeconds();
            return (JsonSerializer.Deserialize<List<Sample>>(File.ReadAllText(PathFile)) ?? new()).Where(s => s.T >= cut).ToList();
        }
        catch { return new(); }
    }

    public static void Save()
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(PathFile)!);
            lock (Lock) File.WriteAllText(PathFile, JsonSerializer.Serialize(_all));
        }
        catch { }
    }

    public static void Start()
    {
        Meter.Read();
        _timer ??= new Timer(_ => Tick(), null, TimeSpan.FromSeconds(20), TimeSpan.FromMinutes(1));
    }

    public static void Stop() { _timer?.Dispose(); _timer = null; Save(); }

    static void Tick()
    {
        try
        {
            var (total, avail) = Native.Memory();
            var top = Processes.Snapshot().OrderByDescending(p => p.Ram).FirstOrDefault();
            var s = new Sample
            {
                T = DateTimeOffset.UtcNow.ToUnixTimeSeconds(), Ram = total == 0 ? 0 : 100.0 * (total - avail) / total, Cpu = Meter.Read(),
                Top = top == null ? "" : top.Name.ToLowerInvariant() + ".exe", TopRam = top?.Ram ?? 0
            };
            long cut = s.T - 24 * 3600;
            lock (Lock) { _all.Add(s); _all.RemoveAll(x => x.T < cut); }
            if (++_n % 5 == 0) Save();
        }
        catch { }
    }

    public static List<Sample> Since(TimeSpan span)
    {
        long cut = DateTimeOffset.UtcNow.Add(-span).ToUnixTimeSeconds();
        lock (Lock) return _all.Where(s => s.T >= cut).ToList();
    }

    /// <summary>Les plus hauts pics de mémoire, espacés d'au moins 15 minutes.</summary>
    public static List<Sample> Peaks(TimeSpan span, int n = 5, int gapSeconds = 900)
    {
        var res = new List<Sample>();
        foreach (var s in Since(span).OrderByDescending(x => x.Ram))
        {
            if (res.All(o => Math.Abs(s.T - o.T) >= gapSeconds)) res.Add(s);
            if (res.Count >= n) break;
        }
        return res;
    }
}
