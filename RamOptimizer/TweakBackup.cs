using System.Text.Json;
using Microsoft.Win32;

namespace RamOptimizer;

public sealed class RegBackup
{
    public string Hive { get; set; } = "";
    public string Key { get; set; } = "";
    public string Name { get; set; } = "";
    public bool Existed { get; set; }
    public string Kind { get; set; } = "String";
    public string Data { get; set; } = "";
}

public sealed class TweakBackup
{
    public DateTime At { get; set; } = DateTime.Now;
    public List<RegBackup> Regs { get; set; } = new();
    public Dictionary<string, string> Svc { get; set; } = new();
}

/// <summary>Valeurs d'origine mémorisées avant chaque tweak, pour un retour exact (%APPDATA%\RamOptimizer\tweak_backup.json).</summary>
public static class Backups
{
    static readonly string PathFile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "RamOptimizer", "tweak_backup.json");
    static readonly object Lock = new();
    static Dictionary<string, TweakBackup> _all = Load();

    static Dictionary<string, TweakBackup> Load()
    {
        try { return JsonSerializer.Deserialize<Dictionary<string, TweakBackup>>(File.ReadAllText(PathFile)) ?? new(); }
        catch { return new(); }
    }

    static void Save()
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(PathFile)!);
            File.WriteAllText(PathFile, JsonSerializer.Serialize(_all));
        }
        catch { }
    }

    public static bool Has(string id) { lock (Lock) return _all.ContainsKey(id); }
    public static TweakBackup? Get(string id) { lock (Lock) return _all.GetValueOrDefault(id); }
    public static List<string> Ids() { lock (Lock) return _all.Keys.ToList(); }
    public static void Put(string id, TweakBackup b) { lock (Lock) { _all[id] = b; Save(); } }
    public static void Remove(string id) { lock (Lock) { if (_all.Remove(id)) Save(); } }

    // ---- lecture / écriture exactes d'une valeur de registre -------------------------------------------------
    public static RegBackup Capture(string hive, string key, string name)
    {
        var b = new RegBackup { Hive = hive, Key = key, Name = name };
        var raw = Reg.GetRaw(hive, key, name);
        if (raw == null) return b;
        b.Existed = true;
        b.Kind = raw.Value.Kind.ToString();
        b.Data = Encode(raw.Value.Value, raw.Value.Kind);
        return b;
    }

    public static void Restore(RegBackup b)
    {
        if (!b.Existed) { Reg.Delete(b.Hive, b.Key, b.Name); return; }
        var kind = Enum.Parse<RegistryValueKind>(b.Kind);
        Reg.Set(b.Hive, b.Key, b.Name, Decode(b.Data, kind), kind);
    }

    static string Encode(object v, RegistryValueKind k) => k switch
    {
        RegistryValueKind.Binary => Convert.ToBase64String((byte[])v),
        RegistryValueKind.MultiString => JsonSerializer.Serialize((string[])v),
        _ => Convert.ToString(v, System.Globalization.CultureInfo.InvariantCulture) ?? ""
    };

    static object Decode(string s, RegistryValueKind k) => k switch
    {
        RegistryValueKind.Binary => Convert.FromBase64String(s),
        RegistryValueKind.MultiString => JsonSerializer.Deserialize<string[]>(s) ?? Array.Empty<string>(),
        RegistryValueKind.DWord => int.Parse(s, System.Globalization.CultureInfo.InvariantCulture),
        RegistryValueKind.QWord => long.Parse(s),
        _ => s
    };
}
