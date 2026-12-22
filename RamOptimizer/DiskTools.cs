using System.Diagnostics;
using Microsoft.VisualBasic.FileIO;

namespace RamOptimizer;

public sealed record DiskItem(string SizeText, string Path, long Size);

public static class DiskTools
{
    static readonly string[] Protected = { "windows", "program files", "program files (x86)", "programdata",
        "$recycle.bin", "system volume information", "recovery", "boot", "efi", "appdata" };

    /// <summary>Plus gros fichiers et dossiers d'un lecteur ; ignore les liens et les éléments illisibles.</summary>
    public static (List<DiskItem> Files, List<DiskItem> Dirs) Scan(string root, int top, IProgress<int>? progress, CancellationToken ct)
    {
        var files = new PriorityQueue<(string, long), long>();
        var dirs = new List<(string, long)>();
        int count = 0;
        var opt = new EnumerationOptions { IgnoreInaccessible = true, AttributesToSkip = FileAttributes.ReparsePoint };

        long Walk(string dir)
        {
            ct.ThrowIfCancellationRequested();
            long sum = 0;
            try
            {
                foreach (var e in new DirectoryInfo(dir).EnumerateFileSystemInfos("*", opt))
                {
                    if (e is FileInfo f)
                    {
                        sum += f.Length;
                        files.Enqueue((f.FullName, f.Length), f.Length);
                        if (files.Count > top) files.Dequeue();
                        if (++count % 5000 == 0) progress?.Report(count);
                    }
                    else sum += Walk(e.FullName);
                }
            }
            catch (Exception ex) when (ex is not OperationCanceledException) { }
            if (dir != root) dirs.Add((dir, sum));
            return sum;
        }

        Walk(root);
        var fl = new List<DiskItem>();
        while (files.TryDequeue(out var f, out _)) fl.Add(new(Fmt.Size(f.Item2), f.Item1, f.Item2));
        fl.Reverse();
        var dl = dirs.OrderByDescending(d => d.Item2).Take(top).Select(d => new DiskItem(Fmt.Size(d.Item2), d.Item1, d.Item2)).ToList();
        return (fl, dl);
    }

    /// <summary>Refuse la racine, les dossiers système, AppData et les dossiers principaux du profil.</summary>
    public static bool Deletable(string path)
    {
        var parts = Path.GetFullPath(path).Substring(Path.GetPathRoot(path)!.Length)
            .Split(Path.DirectorySeparatorChar, StringSplitOptions.RemoveEmptyEntries).Select(p => p.ToLowerInvariant()).ToArray();
        if (parts.Length == 0 || parts.Any(p => Protected.Contains(p))) return false;
        if (parts.Length == 1 && parts[0] is "users" or "pagefile.sys" or "hiberfil.sys" or "swapfile.sys") return false;
        if (parts[0] != "users") return true;
        string[] std = { "documents", "desktop", "downloads", "pictures", "videos", "music", "onedrive" };
        return parts.Length > 3 || (parts.Length == 3 && !std.Contains(parts[2]));
    }

    public static void ToRecycleBin(string path)
    {
        if (Directory.Exists(path)) FileSystem.DeleteDirectory(path, UIOption.OnlyErrorDialogs, RecycleOption.SendToRecycleBin);
        else FileSystem.DeleteFile(path, UIOption.OnlyErrorDialogs, RecycleOption.SendToRecycleBin);
    }

    /// <summary>defrag /O : Windows choisit TRIM (SSD) ou défragmentation (disque dur).</summary>
    public static async Task<int> OptimizeAsync(string drive, Action<string> onLine)
    {
        var psi = new ProcessStartInfo("defrag", $"{drive.TrimEnd('\\')} /O /U /V")
        { CreateNoWindow = true, UseShellExecute = false, RedirectStandardOutput = true };
        using var p = Process.Start(psi)!;
        string? line;
        while ((line = await p.StandardOutput.ReadLineAsync()) != null) onLine(line);
        await p.WaitForExitAsync();
        return p.ExitCode;
    }
}
