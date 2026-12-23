using System.Runtime.InteropServices;

namespace RamOptimizer;

public sealed class CleanItem
{
    public string Id = "", Name = "", Desc = "", Risk = "safe", Pattern = "";
    public bool Default, Special, NeedsAdmin;
    public int MinAge;                       // secondes
    public string[] Stop = Array.Empty<string>();
    public Func<IEnumerable<string>> Dirs = () => Array.Empty<string>();
    public Func<IEnumerable<string>> Files = () => Array.Empty<string>();
}

/// <summary>Nettoyage de fichiers temporaires et de caches (mêmes éléments que la version Python).</summary>
public static class Cleanup
{
    static string Env(string n, string d = "") => Environment.GetEnvironmentVariable(n) ?? d;
    static string Win(params string[] p) => Path.Combine(new[] { Env("SystemRoot", @"C:\Windows") }.Concat(p).ToArray());
    static string Pd(params string[] p) => Path.Combine(new[] { Env("PROGRAMDATA", @"C:\ProgramData") }.Concat(p).ToArray());
    static string La(params string[] p) => Path.Combine(new[] { Env("LOCALAPPDATA") }.Concat(p).ToArray());

    static IEnumerable<string> BrowserDirs()
    {
        string la = Env("LOCALAPPDATA"), ra = Env("APPDATA");
        string[] roots = { Path.Combine(la, @"Google\Chrome\User Data"), Path.Combine(la, @"Microsoft\Edge\User Data"),
            Path.Combine(la, @"BraveSoftware\Brave-Browser\User Data"), Path.Combine(la, @"Vivaldi\User Data"),
            Path.Combine(ra, @"Opera Software\Opera Stable"), Path.Combine(ra, @"Opera Software\Opera GX Stable"),
            Path.Combine(la, @"Opera Software\Opera Stable"), Path.Combine(la, @"Opera Software\Opera GX Stable") };
        string[] names = { "Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache" };
        foreach (var root in roots.Where(Directory.Exists))
        {
            var bases = new List<string> { root };
            try { bases.AddRange(Directory.GetDirectories(root).Where(d => Path.GetFileName(d) is var n && (n == "Default" || n.StartsWith("Profile ")))); } catch { }
            foreach (var b in bases) foreach (var n in names) { var d = Path.Combine(b, n); if (Directory.Exists(d)) yield return d; }
        }
        var ff = La(@"Mozilla\Firefox\Profiles");
        if (Directory.Exists(ff))
            foreach (var d in Directory.GetDirectories(ff)) { var c = Path.Combine(d, "cache2"); if (Directory.Exists(c)) yield return c; }
    }

    public static readonly List<CleanItem> Items = new()
    {
        new() { Id = "temp_user", Name = "Fichiers temporaires (votre session)", Default = true, MinAge = 3600,
            Desc = "Fichiers laissés par les programmes dans votre dossier temporaire. Seuls ceux de plus d'une heure sont supprimés.",
            Dirs = () => new[] { Path.GetTempPath() } },
        new() { Id = "temp_win", Name = "Fichiers temporaires de Windows", Default = true, MinAge = 3600, NeedsAdmin = true,
            Desc = "Même chose pour le dossier temporaire du système.", Dirs = () => new[] { Win("Temp") } },
        new() { Id = "wu", Name = "Cache de Windows Update", Default = true, NeedsAdmin = true, Stop = new[] { "wuauserv", "bits" },
            Desc = "Fichiers de mises à jour déjà téléchargés. Windows les retélécharge si nécessaire.",
            Dirs = () => new[] { Win("SoftwareDistribution", "Download") } },
        new() { Id = "do", Name = "Cache de livraison des mises à jour", Default = true, NeedsAdmin = true,
            Desc = "Copies de mises à jour gardées pour les partager avec d'autres PC.",
            Dirs = () => new[] { Win(@"ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache") } },
        new() { Id = "thumbs", Name = "Miniatures de l'Explorateur", Default = true, Pattern = "thumbcache_*.db",
            Desc = "Aperçus d'images et de vidéos : Windows les recrée automatiquement.",
            Dirs = () => new[] { La(@"Microsoft\Windows\Explorer") } },
        new() { Id = "browsers", Name = "Caches des navigateurs", Default = true,
            Desc = "Images et fichiers de sites gardés en cache. Mots de passe, historique et sessions ne sont pas touchés. Fermez le navigateur pour tout nettoyer.",
            Dirs = BrowserDirs },
        new() { Id = "wer", Name = "Rapports d'erreurs Windows", Default = true, NeedsAdmin = true,
            Desc = "Rapports de plantage déjà générés.",
            Dirs = () => new[] { Pd(@"Microsoft\Windows\WER\ReportArchive"), Pd(@"Microsoft\Windows\WER\ReportQueue") } },
        new() { Id = "recycle", Name = "Corbeille", Risk = "mod", Special = true,
            Desc = "Fichiers supprimés mais pas encore effacés définitivement. Le vidage est irréversible." },
        new() { Id = "shaders", Name = "Caches graphiques des jeux (shaders)", Risk = "mod",
            Desc = "Les jeux les recréent : léger ralentissement au prochain lancement de chaque jeu.",
            Dirs = () => new[] { La("D3DSCache"), La(@"NVIDIA\DXCache"), La(@"NVIDIA\GLCache"), La(@"AMD\DxCache") } },
        new() { Id = "dumps", Name = "Rapports de plantage (écrans bleus)", Risk = "mod", NeedsAdmin = true,
            Desc = "Fichiers utiles pour diagnostiquer un écran bleu. Gardez-les tant que vous avez des plantages.",
            Dirs = () => new[] { Win("Minidump") }, Files = () => new[] { Win("MEMORY.DMP") } },
    };

    [StructLayout(LayoutKind.Sequential)]
    struct RBINFO { public uint cbSize; public long Size, Items; }
    [DllImport("shell32.dll")] static extern int SHQueryRecycleBinW(string? root, ref RBINFO info);
    [DllImport("shell32.dll")] static extern int SHEmptyRecycleBinW(IntPtr hwnd, string? root, uint flags);

    static long RecycleSize()
    {
        var i = new RBINFO { cbSize = (uint)Marshal.SizeOf<RBINFO>() };
        return SHQueryRecycleBinW(null, ref i) == 0 ? i.Size : 0;
    }

    static IEnumerable<FileInfo> OldFiles(string dir, int minAge, string pattern)
    {
        var opt = new EnumerationOptions { RecurseSubdirectories = true, IgnoreInaccessible = true, AttributesToSkip = FileAttributes.ReparsePoint };
        var limit = DateTime.UtcNow.AddSeconds(-minAge);
        foreach (var f in new DirectoryInfo(dir).EnumerateFiles(pattern == "" ? "*" : pattern, opt))
        {
            bool ok = false;
            try { ok = minAge == 0 || f.LastWriteTimeUtc < limit; } catch { }
            if (ok) yield return f;
        }
    }

    public static long Scan(CleanItem it)
    {
        if (it.Special) return RecycleSize();
        long total = 0;
        foreach (var d in it.Dirs().Where(Directory.Exists))
            foreach (var f in OldFiles(d, it.MinAge, it.Pattern)) { try { total += f.Length; } catch { } }
        foreach (var f in it.Files()) { try { total += new FileInfo(f).Length; } catch { } }
        return total;
    }

    public static long Clean(CleanItem it)
    {
        if (it.Special) { long n = RecycleSize(); SHEmptyRecycleBinW(IntPtr.Zero, null, 0x7); return n; }
        var stops = it.Stop.Where(Svc.Running).ToList();
        foreach (var s in stops) Svc.Stop(s);
        if (stops.Count > 0) Thread.Sleep(3000);
        long freed = 0;
        try
        {
            foreach (var d in it.Dirs().Where(Directory.Exists))
            {
                foreach (var f in OldFiles(d, it.MinAge, it.Pattern).ToList())
                {
                    try { long len = f.Length; f.IsReadOnly = false; f.Delete(); freed += len; } catch { }
                }
                if (it.Pattern == "")
                    foreach (var sub in Directory.EnumerateDirectories(d, "*", SearchOption.AllDirectories).OrderByDescending(s => s.Length).ToList())
                        try { Directory.Delete(sub, false); } catch { }
            }
            foreach (var f in it.Files()) { try { long len = new FileInfo(f).Length; File.Delete(f); freed += len; } catch { } }
        }
        finally { foreach (var s in stops) Svc.Start(s); }
        return freed;
    }
}
