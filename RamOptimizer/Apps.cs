using System.Text.Json;
using System.Text.RegularExpressions;

namespace RamOptimizer;

public sealed class CatalogEntry
{
    public string Pattern { get; set; } = "";
    public string Friendly { get; set; } = "";
    public string Risk { get; set; } = "safe";
    public string Desc { get; set; } = "";
}

public sealed record AppRow(string Name, string Pfn, string Friendly, string Risk, string Desc);

/// <summary>Applications Windows préinstallées (UWP) que l'on peut retirer, puis restaurer.</summary>
public static class Apps
{
    static List<CatalogEntry>? _catalog;

    static List<CatalogEntry> Catalog() => _catalog ??= JsonSerializer.Deserialize<List<CatalogEntry>>(
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Assets", "apps_catalog.json")), new JsonSerializerOptions { PropertyNameCaseInsensitive = true }) ?? new();

    static bool Glob(string pattern, string name) =>
        Regex.IsMatch(name, "^" + Regex.Escape(pattern).Replace("\\*", ".*").Replace("\\?", ".") + "$", RegexOptions.IgnoreCase);

    static string Q(string s) => s.Replace("'", "''");

    public static List<AppRow> List()
    {
        var (_, o) = Run.PowerShell("Get-AppxPackage | Where-Object { -not $_.IsFramework -and -not $_.NonRemovable } | Select-Object Name,PackageFamilyName | ConvertTo-Json -Compress", 120000);
        var rows = new List<AppRow>();
        var seen = new HashSet<string>();
        foreach (var e in Diagnostics.ParseList(o))
        {
            string name = e.TryGetProperty("Name", out var n) ? n.GetString() ?? "" : "";
            string pfn = e.TryGetProperty("PackageFamilyName", out var p) ? p.GetString() ?? "" : "";
            var hit = Catalog().FirstOrDefault(c => Glob(c.Pattern, name));
            if (hit != null && seen.Add(name)) rows.Add(new(name, pfn, hit.Friendly, hit.Risk, hit.Desc));
        }
        return rows.OrderBy(r => r.Risk != "safe").ThenBy(r => r.Friendly.ToLowerInvariant()).ToList();
    }

    public static (bool Ok, string Error) Remove(string name)
    {
        var (code, o) = Run.PowerShell($"try {{ Get-AppxPackage -Name '{Q(name)}' | Remove-AppxPackage -ErrorAction Stop }} catch {{ Write-Output $_.Exception.Message; exit 1 }}", 120000);
        return (code == 0, o.Trim());
    }

    /// <summary>"restored", "store" (ouverture du Microsoft Store) ou "fail".</summary>
    public static string Restore(string name, string pfn)
    {
        var (code, _) = Run.PowerShell($"$p = Get-AppxPackage -AllUsers -Name '{Q(name)}'; if (-not $p) {{ exit 2 }}; try {{ $p | ForEach-Object {{ Add-AppxPackage -DisableDevelopmentMode -Register ($_.InstallLocation + '\\AppXManifest.xml') -ErrorAction Stop }} }} catch {{ exit 1 }}", 120000);
        if (code == 0) return "restored";
        if (pfn != "")
        {
            try { System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("ms-windows-store://pdp/?PFN=" + pfn) { UseShellExecute = true }); return "store"; }
            catch { }
        }
        return "fail";
    }
}
