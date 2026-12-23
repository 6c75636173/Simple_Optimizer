using System.Diagnostics;

namespace RamOptimizer;

public sealed record ProcItem(string Name, int Pid, string RamText, string CpuText, string Priority, long Ram, double Cpu);

public static class Processes
{
    static readonly Dictionary<int, (TimeSpan Cpu, DateTime At)> Last = new();

    static readonly HashSet<string> Protected = new(StringComparer.OrdinalIgnoreCase)
    { "system", "registry", "smss", "csrss", "wininit", "winlogon", "services", "lsass", "svchost", "dwm", "fontdrvhost", "memory compression", "ramoptimizer" };

    public static bool CanKill(string name) => !Protected.Contains(name);

    public static string PriorityText(ProcessPriorityClass p) => p switch
    {
        ProcessPriorityClass.Idle => "Très basse", ProcessPriorityClass.BelowNormal => "Basse", ProcessPriorityClass.Normal => "Normale",
        ProcessPriorityClass.AboveNormal => "Élevée", ProcessPriorityClass.High => "Haute", _ => "?"
    };

    /// <summary>Photo des processus ; la charge processeur se calcule entre deux appels.</summary>
    public static List<ProcItem> Snapshot()
    {
        var now = DateTime.UtcNow;
        var list = new List<ProcItem>();
        foreach (var p in Process.GetProcesses())
        {
            using (p)
            {
                try
                {
                    double cpu = 0;
                    try
                    {
                        var total = p.TotalProcessorTime;
                        if (Last.TryGetValue(p.Id, out var prev) && now > prev.At)
                            cpu = Math.Clamp((total - prev.Cpu).TotalMilliseconds / ((now - prev.At).TotalMilliseconds * Environment.ProcessorCount) * 100, 0, 100);
                        Last[p.Id] = (total, now);
                    }
                    catch { }
                    string prio = "–";
                    try { prio = PriorityText(p.PriorityClass); } catch { }
                    long ram = p.WorkingSet64;
                    list.Add(new ProcItem(p.ProcessName, p.Id, Fmt.Size(ram), cpu >= 0.05 ? $"{cpu:0.0} %" : "", prio, ram, cpu));
                }
                catch { }
            }
        }
        var alive = list.Select(i => i.Pid).ToHashSet();
        foreach (var k in Last.Keys.Where(k => !alive.Contains(k)).ToList()) Last.Remove(k);
        return list;
    }

    public static void Kill(int pid) { using var p = Process.GetProcessById(pid); p.Kill(); }

    public static void SetPriority(int pid, ProcessPriorityClass c) { using var p = Process.GetProcessById(pid); p.PriorityClass = c; }
}
