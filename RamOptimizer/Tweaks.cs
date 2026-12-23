using System.Text.Json;
using System.Text.Json.Serialization;

namespace RamOptimizer;

public sealed class RegDef
{
    public string Hive { get; set; } = "HKCU";
    public string Key { get; set; } = "";
    public string Name { get; set; } = "";
    public JsonElement On { get; set; }
    public JsonElement Off { get; set; }
}

public sealed class SvcDef
{
    public string Name { get; set; } = "";
    public string Restore { get; set; } = "demand";
}

/// <summary>Un réglage Windows réversible ; les définitions viennent de Assets/tweaks.json.</summary>
public sealed class Tweak
{
    public string Id { get; set; } = "";
    public string Cat { get; set; } = "";
    public string Name { get; set; } = "";
    public string What { get; set; } = "";
    public string Win { get; set; } = "";
    public string Lose { get; set; } = "";
    public string Tag { get; set; } = "";
    public string Risk { get; set; } = "safe";
    public string Rec { get; set; } = "";
    public string Only { get; set; } = "";
    public bool Reboot { get; set; }
    public bool Explorer { get; set; }
    public bool Special { get; set; }
    public List<RegDef> Regs { get; set; } = new();
    public List<SvcDef> Svcs { get; set; } = new();
    public string[]? CmdOn { get; set; }
    public string[]? CmdOff { get; set; }

    public string RiskText => Risk switch { "safe" => "Sûr", "mod" => "Modéré", _ => "Avancé" };
    public bool Visible(string profile) => !(Only == "d" && profile == "user") && Id != "tcp_nodelay";
    public bool Recommended(string profile) => Rec.Contains(profile == "user" ? 'u' : 'd');

    /// <summary>true = appliqué, false = non appliqué, null = non détectable.</summary>
    public bool? State()
    {
        try
        {
            if (Special) return SpecialState();
            var checks = Regs.Select(r => Reg.Matches(Reg.Get(r.Hive, r.Key, r.Name), r.On)).ToList();
            foreach (var s in Svcs)
            {
                var m = Svc.Mode(s.Name);
                if (m != null) checks.Add(m == "disabled");
            }
            return checks.Count == 0 ? null : checks.All(c => c);
        }
        catch { return null; }
    }

    bool? SpecialState()
    {
        const string Power = @"SYSTEM\CurrentControlSet\Control\Power", Fs = @"SYSTEM\CurrentControlSet\Control\FileSystem";
        switch (Id)
        {
            case "hibernate": return Reg.Get("HKLM", Power, "HibernateEnabled") is int h ? h == 0 : null;
            case "lastaccess": return Reg.Get("HKLM", Fs, "NtfsDisableLastAccessUpdate") is int l ? (l & 1) == 1 : null;
            case "ntfs_8dot3_off": return Reg.Get("HKLM", Fs, "NtfsDisable8dot3NameCreation") is int n ? n == 1 : null;
            default: return null;
        }
    }

    public void Apply()
    {
        foreach (var r in Regs) Reg.Set(r.Hive, r.Key, r.Name, Reg.FromJson(r.On)!);
        foreach (var s in Svcs.Where(s => Svc.Mode(s.Name) != null))
        {
            if (!Svc.SetMode(s.Name, "disabled")) throw new InvalidOperationException("sc config refusé pour " + s.Name);
            Svc.Stop(s.Name);
        }
        if (CmdOn != null) Run.Checked(CmdOn);
    }

    public void Revert()
    {
        foreach (var r in Regs)
        {
            var off = Reg.FromJson(r.Off);
            if (off == null) Reg.Delete(r.Hive, r.Key, r.Name); else Reg.Set(r.Hive, r.Key, r.Name, off);
        }
        foreach (var s in Svcs.Where(s => Svc.Mode(s.Name) != null))
        {
            if (!Svc.SetMode(s.Name, s.Restore)) throw new InvalidOperationException("sc config refusé pour " + s.Name);
            if (s.Restore.StartsWith("auto")) Svc.Start(s.Name);
        }
        if (CmdOff != null) Run.Checked(CmdOff);
    }

    public static List<Tweak> LoadAll()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "Assets", "tweaks.json");
        var opt = new JsonSerializerOptions { PropertyNameCaseInsensitive = true };
        return JsonSerializer.Deserialize<List<Tweak>>(File.ReadAllText(path), opt) ?? new();
    }
}
