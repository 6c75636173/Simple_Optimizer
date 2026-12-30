using System.Text.Json;
using System.Text.RegularExpressions;

namespace RamOptimizer;

public sealed record EventRow(string Time, string Kind, string Label, string Detail, string Tip);
public sealed record DiagSummary(List<EventRow> Rows, Dictionary<string, int> Counts, List<(string Name, int N)> Apps,
                                 List<(string Name, int N)> Services, string Verdict, string Sev);
public sealed record DiskRow(string Mount, long Total, long Free, double FreePct, string Sev);
public sealed record SmartRow(string Name, string Media, string Health, long Size, double? Temp, double? Wear, double? Hours, string Sev, List<string> Issues);

/// <summary>Stabilité (journaux Windows), espace disque et santé SMART : même logique que la version Python.</summary>
public static class Diagnostics
{
    static readonly Dictionary<string, string> KindLabel = new()
    {
        ["bsod"] = "Écran bleu", ["unexpected"] = "Arrêt inattendu", ["gpu"] = "Pilote graphique relancé", ["disk"] = "Erreur de disque",
        ["hardware"] = "Erreur matérielle", ["service"] = "Service planté", ["app"] = "Application plantée", ["hang"] = "Application bloquée"
    };
    static readonly Dictionary<string, string> KindTip = new()
    {
        ["unexpected"] = "Le PC s'est éteint sans arrêt propre. Si cela se répète : alimentation, température, pilotes.",
        ["gpu"] = "Le pilote graphique a cessé de répondre puis a été relancé : pilote GPU ou surchauffe.",
        ["disk"] = "Vérifiez l'état du disque (SMART) et ses câbles, puis lancez chkdsk.",
        ["hardware"] = "Erreur signalée par le matériel (processeur, RAM, bus) : souvent sans gravité si isolée.",
        ["service"] = "Un service Windows s'est arrêté seul.", ["hang"] = "Le programme a cessé de répondre."
    };
    static readonly Dictionary<string, string> HealthFr = new() { ["Healthy"] = "Bonne", ["Warning"] = "À surveiller", ["Unhealthy"] = "Mauvaise" };
    static readonly Dictionary<string, int> Rank = new() { ["ok"] = 0, ["warn"] = 1, ["bad"] = 2 };

    public static string Label(string kind) => KindLabel.GetValueOrDefault(kind, kind);

    static JsonDocument? _scripts;
    static string Script(string name)
    {
        _scripts ??= JsonDocument.Parse(File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Assets", "scripts.json")));
        return _scripts.RootElement.GetProperty(name).GetString() ?? "";
    }

    static JsonDocument? _bug;
    static (string Name, string Tip) Bugcheck(string text)
    {
        var m = Regex.Match(text ?? "", "0x([0-9a-fA-F]+)");
        if (!m.Success) return ("", "");
        long code = Convert.ToInt64(m.Groups[1].Value, 16);
        _bug ??= JsonDocument.Parse(File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Assets", "bugchecks.json")));
        if (_bug.RootElement.TryGetProperty(code.ToString(), out var e))
            return (e.GetProperty("name").GetString() ?? "", e.GetProperty("tip").GetString() ?? "");
        return ($"code 0x{code:X}", "Recherchez ce code d'arrêt sur le site de Microsoft pour identifier la cause.");
    }

    /// <summary>ConvertTo-Json renvoie un objet seul, un tableau ou rien : on ramène tout à une liste.</summary>
    public static List<JsonElement> ParseList(string output)
    {
        var list = new List<JsonElement>();
        output = output.Trim();
        if (output == "") return list;
        try
        {
            var root = JsonDocument.Parse(output).RootElement.Clone();
            if (root.ValueKind == JsonValueKind.Array) list.AddRange(root.EnumerateArray());
            else if (root.ValueKind == JsonValueKind.Object) list.Add(root);
        }
        catch { }
        return list;
    }

    static string Str(JsonElement e, string p) => e.TryGetProperty(p, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() ?? "" : "";
    static double? Num(JsonElement e, string p) => e.TryGetProperty(p, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetDouble() : null;

    public static DiagSummary ScanEvents(int days = 30)
    {
        var (_, o) = Run.PowerShell(Script("events").Replace("{days}", days.ToString()), 240000);
        var items = new List<(string K, DateTime T, string P0, string P3)>();
        foreach (var e in ParseList(o))
        {
            string k = Str(e, "k") == "unexpected2" ? "unexpected" : Str(e, "k");
            if (KindLabel.ContainsKey(k) && DateTime.TryParse(Str(e, "t"), out var t)) items.Add((k, t, Str(e, "p0"), Str(e, "p3")));
        }
        items.Sort((a, b) => a.T.CompareTo(b.T));
        var bsods = items.Where(x => x.K == "bsod").Select(x => x.T).ToList();
        var kept = new List<(string K, DateTime T, string P0, string P3)>();
        DateTime? lastUnexp = null;
        foreach (var x in items)
        {
            if (x.K == "unexpected")
            {
                if (bsods.Any(b => Math.Abs((x.T - b).TotalSeconds) <= 900)) continue;  // déjà expliqué par un écran bleu
                if (lastUnexp != null && (x.T - lastUnexp.Value).TotalSeconds <= 600) continue;
                lastUnexp = x.T;
            }
            kept.Add(x);
        }
        var counts = kept.GroupBy(x => x.K).ToDictionary(g => g.Key, g => g.Count());
        var apps = new Dictionary<string, int>(); var svcs = new Dictionary<string, int>(); var rows = new List<EventRow>();
        foreach (var x in Enumerable.Reverse(kept))
        {
            string detail = x.P0, tip = KindTip.GetValueOrDefault(x.K, "");
            if (x.K == "bsod") { var (n, t2) = Bugcheck(x.P0); detail = n == "" ? "code inconnu" : n; if (t2 != "") tip = t2; }
            else if (x.K == "app")
            {
                apps[x.P0] = apps.GetValueOrDefault(x.P0) + 1;
                if (x.P3 != "" && !x.P3.Equals(x.P0, StringComparison.OrdinalIgnoreCase)) detail = $"{x.P0} (module : {x.P3})";
            }
            else if (x.K == "service") svcs[x.P0] = svcs.GetValueOrDefault(x.P0) + 1;
            rows.Add(new(x.T.ToString("dd/MM HH:mm"), x.K, KindLabel[x.K], detail, tip));
        }
        var (verdict, sev) = Verdict(counts);
        return new(rows, counts, Top(apps), Top(svcs), verdict, sev);
    }

    static List<(string, int)> Top(Dictionary<string, int> d) => d.OrderByDescending(x => x.Value).Take(5).Select(x => (x.Key, x.Value)).ToList();

    static (string, string) Verdict(Dictionary<string, int> c)
    {
        int n(string k) => c.GetValueOrDefault(k);
        int crit = n("bsod") * 3 + n("hardware") * 3 + n("disk") * 3 + n("unexpected") * 2 + n("gpu");
        if (crit == 0) return n("app") < 15 ? ("Bonne", "ok") : ("À surveiller", "warn");
        return crit < 6 ? ("À surveiller", "warn") : ("Problématique", "bad");
    }

    public static List<DiskRow> Disks()
    {
        var list = new List<DiskRow>();
        foreach (var d in DriveInfo.GetDrives().Where(d => d.DriveType == DriveType.Fixed && d.IsReady))
        {
            double pct = d.TotalSize > 0 ? 100.0 * d.AvailableFreeSpace / d.TotalSize : 100;
            string sev = pct < 10 || d.AvailableFreeSpace < 10L * 1024 * 1024 * 1024 ? "bad" : pct < 20 ? "warn" : "ok";
            list.Add(new(d.Name, d.TotalSize, d.AvailableFreeSpace, pct, sev));
        }
        return list;
    }

    public static List<SmartRow> Smart()
    {
        var list = new List<SmartRow>();
        var (_, o) = Run.PowerShell(Script("smart"), 90000);
        foreach (var r in ParseList(o))
        {
            string health = Str(r, "health"), sev = "ok";
            var issues = new List<string>();
            void Worse(string s) { if (Rank[s] > Rank[sev]) sev = s; }
            if (health == "Unhealthy") { Worse("bad"); issues.Add("santé : Mauvaise"); }
            else if (health == "Warning") { Worse("warn"); issues.Add("santé : À surveiller"); }
            double? wear = Num(r, "wear"), temp = Num(r, "temp");
            if (wear >= 80) { Worse(wear >= 95 ? "bad" : "warn"); issues.Add($"usure : {wear:0} %"); }
            if (temp >= 70) { Worse("warn"); issues.Add($"température : {temp:0} °C"); }
            string name = Str(r, "name").Trim();
            list.Add(new(name == "" ? "Disque" : name, Str(r, "media") is { Length: > 0 } m ? m : "?", HealthFr.GetValueOrDefault(health, health == "" ? "?" : health),
                (long)(Num(r, "size") ?? 0), temp, wear, Num(r, "hours"), sev, issues));
        }
        return list;
    }
}
