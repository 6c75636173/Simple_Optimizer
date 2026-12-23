using System.Diagnostics;
using Microsoft.Win32;

namespace RamOptimizer;

public sealed class StartEntry
{
    public string Kind = "", Name = "", Type = "Démarrage", Cmd = "", Exe = "", Hint = "", SName = "";
    public string AHive = "HKCU", APath = "", AName = "";
    public bool Enabled;
    public long Ram;
    public string RamText => Ram > 0 ? Fmt.Size(Ram) : "";
}

/// <summary>Programmes et services lancés automatiquement ; activation/désactivation réversible.</summary>
public static class StartupApps
{
    const string Approved = @"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved";
    const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    const string RunKey32 = @"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run";
    const string Sm = @"Microsoft\Windows\Start Menu\Programs\Startup";

    static readonly string[] Keep = { "securityhealth", "defender", "windows security", "ctfmon", "realtek", "rthd", "synaptics", "touchpad", "elantech" };
    static readonly string[] Dev = { "postgres", "mysql", "mariadb", "mongo", "redis", "docker", "sqlserver", "mssql", "apache", "nginx", "wamp", "xampp", "vmware", "virtualbox", "wsl" };
    static readonly string[] Opt = { "discord", "spotify", "steam", "epic", "teams", "onedrive", "adobe", "skype", "githubdesktop", "github desktop",
        "armoury", "asus", "glass", "ccleaner", "opera", "brave", "zoom", "slack", "whatsapp", "telegram", "battle.net", "ubisoft", "uplay", "riot",
        "logitech", "razer", "corsair", "icue", "dropbox", "google drive", "updater", "update", "overlay", "microsoftedgeautolaunch", "msedge",
        "jusched", "utorrent", "bittorrent", "itunes", "quicktime", "acrotray", "yourphone", "phone link", "cortana" };

    static string ExeName(string cmd)
    {
        cmd = Environment.ExpandEnvironmentVariables((cmd ?? "").Trim());
        string path;
        if (cmd.StartsWith('"')) { int e = cmd.IndexOf('"', 1); path = e > 0 ? cmd[1..e] : cmd[1..]; }
        else
        {
            var m = System.Text.RegularExpressions.Regex.Match(cmd, @"^(.+?\.(?:exe|bat|cmd|com))(\s|$)", System.Text.RegularExpressions.RegexOptions.IgnoreCase);
            path = m.Success ? m.Groups[1].Value : cmd.Split(' ')[0];
        }
        try { return Path.GetFileName(path).ToLowerInvariant(); } catch { return ""; }
    }

    static string HintFor(StartEntry e, string profile)
    {
        string s = (e.Name + " " + e.Cmd).ToLowerInvariant();
        if (Keep.Any(s.Contains)) return "À garder";
        if (Dev.Any(s.Contains)) return profile == "user" ? "Optionnel" : "Dev (à la demande)";
        return Opt.Any(s.Contains) ? "Optionnel" : "";
    }

    static bool ApprovedEnabled(string hive, string path, string name) =>
        Reg.Get(hive, path, name) is byte[] { Length: > 0 } b ? b[0] % 2 == 0 : true;  // 02/06 activé, 03/07 désactivé

    static void SetApproved(string hive, string path, string name, bool enabled)
    {
        var data = new byte[12];
        if (enabled) data[0] = 2;
        else { data[0] = 3; BitConverter.GetBytes(DateTime.UtcNow.ToFileTimeUtc()).CopyTo(data, 4); }
        Reg.Set(hive, path, name, data, RegistryValueKind.Binary);
    }

    static Dictionary<string, long> RamByProcess()
    {
        var d = new Dictionary<string, long>();
        foreach (var p in Process.GetProcesses())
            using (p) { try { d[p.ProcessName.ToLowerInvariant() + ".exe"] = d.GetValueOrDefault(p.ProcessName.ToLowerInvariant() + ".exe") + p.WorkingSet64; } catch { } }
        return d;
    }

    public static List<StartEntry> Collect(Dictionary<string, string> svcOrig, string profile)
    {
        var list = new List<StartEntry>();
        var ram = RamByProcess();
        foreach (var (hive, path, apath) in new[] { ("HKCU", RunKey, Approved + @"\Run"), ("HKLM", RunKey, Approved + @"\Run"), ("HKLM", RunKey32, Approved + @"\Run32") })
            foreach (var n in Reg.ValueNames(hive, path))
                if (Reg.Get(hive, path, n) is string cmd)
                    list.Add(new() { Kind = "reg", Name = n, Cmd = cmd, Exe = ExeName(cmd), AHive = hive, APath = apath, AName = n, Enabled = ApprovedEnabled(hive, apath, n) });
        foreach (var (folder, hive) in new[] { (Path.Combine(Environment.GetEnvironmentVariable("APPDATA") ?? "", Sm), "HKCU"), (Path.Combine(Environment.GetEnvironmentVariable("PROGRAMDATA") ?? "", Sm), "HKLM") })
        {
            if (!Directory.Exists(folder)) continue;
            foreach (var f in Directory.GetFiles(folder).Where(f => !Path.GetFileName(f).Equals("desktop.ini", StringComparison.OrdinalIgnoreCase)))
            {
                string fn = Path.GetFileName(f), ap = Approved + @"\StartupFolder";
                list.Add(new() { Kind = "folder", Name = Path.GetFileNameWithoutExtension(f), Cmd = f, AHive = hive, APath = ap, AName = fn, Enabled = ApprovedEnabled(hive, ap, fn) });
            }
        }
        foreach (var e in list) e.Ram = ram.GetValueOrDefault(e.Exe);

        const string SvcKey = @"SYSTEM\CurrentControlSet\Services\";
        foreach (var n in Reg.SubKeys("HKLM", SvcKey.TrimEnd('\\')))
        {
            if (Reg.Get("HKLM", SvcKey + n, "Start") is not int start) continue;
            if (Reg.Get("HKLM", SvcKey + n, "Type") is not int type || (type & 0x30) == 0) continue;  // services Win32 uniquement
            if (start != 2 && !svcOrig.ContainsKey(n)) continue;
            string bp = Reg.Get("HKLM", SvcKey + n, "ImagePath") as string ?? "", low = bp.ToLowerInvariant();
            if (low.Contains(@"\windows\") || low.Contains("svchost") || low.Contains("%systemroot%")) continue;
            string disp = Reg.Get("HKLM", SvcKey + n, "DisplayName") as string ?? n;
            if (disp.StartsWith('@')) disp = n;  // nom localisé indisponible
            list.Add(new() { Kind = "service", Name = disp, SName = n, Type = "Service", Cmd = bp, Exe = ExeName(bp), Enabled = start == 2 });
        }
        foreach (var e in list) e.Hint = HintFor(e, profile);
        return list.OrderByDescending(e => e.Ram).ThenBy(e => e.Name.ToLowerInvariant()).ToList();
    }

    public static void Set(StartEntry e, bool enabled, Dictionary<string, string> svcOrig)
    {
        if (e.Kind is "reg" or "folder") { SetApproved(e.AHive, e.APath, e.AName, enabled); return; }
        if (!enabled)
        {
            var cur = Svc.Mode(e.SName);
            if (cur is "auto" or "delayed-auto") svcOrig[e.SName] = cur;
            if (!Svc.SetMode(e.SName, "demand")) throw new InvalidOperationException("sc config refusé (droits admin ?)");
            Svc.Stop(e.SName);
        }
        else
        {
            if (!Svc.SetMode(e.SName, svcOrig.GetValueOrDefault(e.SName, "auto"))) throw new InvalidOperationException("sc config refusé (droits admin ?)");
            svcOrig.Remove(e.SName);
        }
        e.Enabled = enabled;
    }
}
