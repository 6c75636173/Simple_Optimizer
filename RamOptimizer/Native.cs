using System.Diagnostics;
using System.Runtime.InteropServices;

namespace RamOptimizer;

public static class Native
{
    [StructLayout(LayoutKind.Sequential)]
    struct MEMORYSTATUSEX
    {
        public uint dwLength, dwMemoryLoad;
        public ulong ullTotalPhys, ullAvailPhys, ullTotalPageFile, ullAvailPageFile, ullTotalVirtual, ullAvailVirtual, ullAvailExtendedVirtual;
    }

    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GlobalMemoryStatusEx(ref MEMORYSTATUSEX s);
    [DllImport("kernel32.dll")] static extern bool GetSystemTimes(out long idle, out long kernel, out long user);
    [DllImport("kernel32.dll", EntryPoint = "K32EmptyWorkingSet")] static extern bool EmptyWorkingSet(IntPtr process);

    /// <summary>(total, disponible) en octets.</summary>
    public static (ulong Total, ulong Available) Memory()
    {
        var s = new MEMORYSTATUSEX { dwLength = (uint)Marshal.SizeOf<MEMORYSTATUSEX>() };
        GlobalMemoryStatusEx(ref s);
        return (s.ullTotalPhys, s.ullAvailPhys);
    }

    /// <summary>Mesure de charge processeur indépendante (chaque appelant a la sienne).</summary>
    public sealed class CpuMeter
    {
        long _idle, _total;
        public double Read()
        {
            GetSystemTimes(out long idle, out long kernel, out long user);
            long total = kernel + user, dTotal = total - _total, dIdle = idle - _idle;
            _total = total; _idle = idle;
            return dTotal <= 0 ? 0 : Math.Clamp(100.0 * (dTotal - dIdle) / dTotal, 0, 100);
        }
    }

    static long _idle, _total;

    /// <summary>Charge du processeur (0-100) depuis le dernier appel.</summary>
    public static double CpuPercent()
    {
        GetSystemTimes(out long idle, out long kernel, out long user);
        long total = kernel + user, dTotal = total - _total, dIdle = idle - _idle;
        _total = total; _idle = idle;
        return dTotal <= 0 ? 0 : Math.Clamp(100.0 * (dTotal - dIdle) / dTotal, 0, 100);
    }

    /// <summary>Réduit le working set des processus accessibles ; Windows recharge les pages au besoin.</summary>
    public static int TrimWorkingSets()
    {
        int n = 0;
        foreach (var p in Process.GetProcesses())
        {
            using (p)
            {
                if (p.Id is 0 or 4) continue;
                try { if (EmptyWorkingSet(p.Handle)) n++; } catch { /* accès refusé : ignoré */ }
            }
        }
        return n;
    }
}

public static class Fmt
{
    public static string Size(double b)
    {
        string[] u = { "o", "Ko", "Mo", "Go", "To" };
        int i = 0;
        while (b >= 1024 && i < u.Length - 1) { b /= 1024; i++; }
        return $"{b:0.#} {u[i]}";
    }
}
