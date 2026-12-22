using System.Diagnostics;

namespace RamOptimizer;

/// <summary>Démarrage avec Windows : tâche planifiée à l'ouverture de session, droits maximaux, sans UAC.</summary>
public static class Startup
{
    const string Task = "RamOptimizerWinUI";

    static int Run(string args)
    {
        using var p = Process.Start(new ProcessStartInfo("schtasks", args) { CreateNoWindow = true, UseShellExecute = false })!;
        p.WaitForExit();
        return p.ExitCode;
    }

    public static bool Enabled() => Run($"/Query /TN {Task}") == 0;

    public static bool Set(bool on)
    {
        if (!on) return Run($"/Delete /TN {Task} /F") == 0;
        string exe = Environment.ProcessPath ?? "";
        return Run($"/Create /TN {Task} /TR \"\\\"{exe}\\\"\" /SC ONLOGON /RL HIGHEST /DELAY 0000:15 /F") == 0;
    }
}
