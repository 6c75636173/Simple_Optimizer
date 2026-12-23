namespace RamOptimizer;

/// <summary>Libère la mémoire automatiquement quand l'utilisation dépasse le seuil choisi.</summary>
public static class AutoRam
{
    static Timer? _timer;
    static DateTime _last = DateTime.MinValue;

    public static event Action<string>? Freed;
    public static string LastMessage { get; private set; } = "";

    public static void Start() => _timer ??= new Timer(_ => Tick(), null, TimeSpan.FromSeconds(5), TimeSpan.FromSeconds(5));

    public static void Stop() { _timer?.Dispose(); _timer = null; }

    static void Tick()
    {
        var s = Settings.Current;
        if (!s.AutoFree || (DateTime.UtcNow - _last).TotalSeconds < s.AutoCooldown) return;
        var (total, avail) = Native.Memory();
        if (total == 0 || 100.0 * (total - avail) / total < s.AutoThreshold) return;
        _last = DateTime.UtcNow;
        Native.TrimWorkingSets();
        Thread.Sleep(600);
        var after = Native.Memory().Available;
        var gained = after > avail ? after - avail : 0UL;
        LastMessage = $"{DateTime.Now:HH:mm} : {Fmt.Size(gained)} libérés (seuil {s.AutoThreshold} %)";
        Freed?.Invoke(LastMessage);
    }
}
