using System.Management;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;

namespace RamOptimizer;

public sealed record PowerPlan(string Guid, string Name, bool Active);

public sealed record BatteryState(
    bool HasBattery, int Percent, bool AcOnline, bool Charging, int? SecondsLeft,
    double? PowerWatts,      // positif en charge, négatif en décharge
    double? Volts, long? RemainingMwh, long? FullMwh, long? DesignMwh, int? Cycles, string Maker)
{
    public double? HealthPercent => FullMwh is > 0 && DesignMwh is > 0 ? 100.0 * FullMwh / DesignMwh : null;
}

/// <summary>État et santé de la batterie (GetSystemPowerStatus + WMI), plans d'alimentation (powercfg).</summary>
public static class BatteryInfo
{
    [StructLayout(LayoutKind.Sequential)]
    struct SYSTEM_POWER_STATUS
    {
        public byte AC, Flag, Percent, SaverFlag;
        public uint LifeTime, FullLifeTime;
    }
    [DllImport("kernel32.dll")] static extern bool GetSystemPowerStatus(out SYSTEM_POWER_STATUS s);

    static long? _design, _full; static int? _cycles; static string _maker = ""; static DateTime _staticAt = DateTime.MinValue;

    static ManagementBaseObject? First(string cls)
    {
        try
        {
            using var s = new ManagementObjectSearcher(@"root\WMI", $"SELECT * FROM {cls}");
            foreach (var o in s.Get()) return o;
        }
        catch { }
        return null;
    }

    static long? L(ManagementBaseObject? o, string p) { try { return o?[p] == null ? null : Convert.ToInt64(o[p]); } catch { return null; } }

    /// <summary>Capacité d'origine, capacité actuelle et cycles : lus au plus toutes les 5 minutes.</summary>
    static void RefreshStatic()
    {
        if ((DateTime.Now - _staticAt).TotalMinutes < 5) return;
        _staticAt = DateTime.Now;
        var sd = First("BatteryStaticData");
        _design = L(sd, "DesignedCapacity");
        _maker = (sd?["ManufactureName"] as string)?.Trim() ?? "";
        _full = L(First("BatteryFullChargedCapacity"), "FullChargedCapacity");
        _cycles = (int?)L(First("BatteryCycleCount"), "CycleCount");
        if (_cycles == 0) _cycles = null;  // beaucoup de portables ne renseignent pas cette valeur
    }

    public static BatteryState Read()
    {
        GetSystemPowerStatus(out var s);
        if (s.Flag == 128 || s.Percent == 255 && s.Flag == 255) return new(false, 0, s.AC == 1, false, null, null, null, null, null, null, null, "");
        RefreshStatic();
        var st = First("BatteryStatus");
        double? watts = null, volts = null;
        long? remaining = L(st, "RemainingCapacity");
        if (st != null)
        {
            long charge = L(st, "ChargeRate") ?? 0, discharge = L(st, "DischargeRate") ?? 0;
            if (charge > 0) watts = charge / 1000.0; else if (discharge > 0) watts = -discharge / 1000.0;
            if (L(st, "Voltage") is > 0 and var mv) volts = mv / 1000.0;
        }
        bool charging = (s.Flag & 8) != 0;
        int? left = s.LifeTime == 0xFFFFFFFF ? null : (int)s.LifeTime;
        return new(true, s.Percent, s.AC == 1, charging, left, watts, volts, remaining, _full, _design, _cycles, _maker);
    }

    // ---- plans d'alimentation ----------------------------------------------------------------------------------
    static readonly Regex PlanRx = new(@"([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\s+\((.+?)\)(\s*\*)?");

    public static List<PowerPlan> Plans()
    {
        var (_, o) = Run.Quiet(new[] { "powercfg", "/list" });
        return PlanRx.Matches(o).Select(m => new PowerPlan(m.Groups[1].Value, m.Groups[2].Value, m.Groups[3].Success)).ToList();
    }

    public static bool SetPlan(string guid) => Run.Quiet(new[] { "powercfg", "/setactive", guid }).Code == 0;

    public static string? ReportPath()
    {
        string path = Path.Combine(Path.GetTempPath(), "ramoptimizer-battery-report.html");
        return Run.Quiet(new[] { "powercfg", "/batteryreport", "/output", path }).Code == 0 && File.Exists(path) ? path : null;
    }

    public static string Duration(int seconds) => seconds >= 3600 ? $"{seconds / 3600} h {seconds % 3600 / 60:00} min" : $"{seconds / 60} min";
}
