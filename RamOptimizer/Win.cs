using System.Diagnostics;
using System.Text.Json;
using Microsoft.Win32;

namespace RamOptimizer;

/// <summary>Registre, services et commandes Windows.</summary>
public static class Reg
{
    static RegistryKey Base(string hive) =>
        RegistryKey.OpenBaseKey(hive == "HKLM" ? RegistryHive.LocalMachine : RegistryHive.CurrentUser, RegistryView.Registry64);

    public static object? Get(string hive, string key, string name)
    {
        try { using var b = Base(hive); using var k = b.OpenSubKey(key); return k?.GetValue(name); }
        catch { return null; }
    }

    public static void Set(string hive, string key, string name, object value, RegistryValueKind? kind = null)
    {
        using var b = Base(hive); using var k = b.CreateSubKey(key, true);
        k.SetValue(name, value, kind ?? (value is string ? RegistryValueKind.String : RegistryValueKind.DWord));
    }

    public static void Delete(string hive, string key, string name)
    {
        try { using var b = Base(hive); using var k = b.OpenSubKey(key, true); k?.DeleteValue(name, false); } catch { }
    }

    public static string[] ValueNames(string hive, string key)
    {
        try { using var b = Base(hive); using var k = b.OpenSubKey(key); return k?.GetValueNames() ?? Array.Empty<string>(); }
        catch { return Array.Empty<string>(); }
    }

    public static string[] SubKeys(string hive, string key)
    {
        try { using var b = Base(hive); using var k = b.OpenSubKey(key); return k?.GetSubKeyNames() ?? Array.Empty<string>(); }
        catch { return Array.Empty<string>(); }
    }

    /// <summary>Valeur JSON (nombre ou texte) -> valeur de registre.</summary>
    public static object? FromJson(JsonElement e) => e.ValueKind switch
    {
        JsonValueKind.Number => e.GetInt32(),
        JsonValueKind.String => e.GetString(),
        _ => null
    };

    public static bool Matches(object? current, JsonElement wanted) => wanted.ValueKind switch
    {
        JsonValueKind.Number => current is int or long or uint && Convert.ToInt64(current) == wanted.GetInt64(),
        JsonValueKind.String => current is string s && s == wanted.GetString(),
        _ => false
    };
}

public static class Run
{
    /// <summary>Exécute une commande sans fenêtre ; renvoie (code, sortie).</summary>
    public static (int Code, string Output) Quiet(IEnumerable<string> cmd)
    {
        var list = cmd.ToList();
        var psi = new ProcessStartInfo(list[0]) { CreateNoWindow = true, UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true };
        foreach (var a in list.Skip(1)) psi.ArgumentList.Add(a);
        using var p = Process.Start(psi)!;
        string o = p.StandardOutput.ReadToEnd();
        p.WaitForExit();
        return (p.ExitCode, o);
    }

    public static void Checked(IEnumerable<string> cmd)
    {
        var (code, _) = Quiet(cmd);
        if (code != 0) throw new InvalidOperationException("commande refusée : " + string.Join(" ", cmd));
    }
}

public static class Svc
{
    const string Key = @"SYSTEM\CurrentControlSet\Services\";

    /// <summary>auto | delayed-auto | demand | disabled | boot | null (service absent).</summary>
    public static string? Mode(string name)
    {
        var start = Reg.Get("HKLM", Key + name, "Start");
        if (start is not int s) return null;
        if (s == 2) return Reg.Get("HKLM", Key + name, "DelayedAutostart") is 1 ? "delayed-auto" : "auto";
        return s switch { 3 => "demand", 4 => "disabled", _ => "boot" };
    }

    public static bool SetMode(string name, string mode) => Run.Quiet(new[] { "sc", "config", name, "start=", mode }).Code == 0;
    public static void Stop(string name) => Run.Quiet(new[] { "sc", "stop", name });
    public static void Start(string name) => Run.Quiet(new[] { "sc", "start", name });
    public static bool Running(string name) => Run.Quiet(new[] { "sc", "query", name }).Output.Contains("RUNNING");
}
