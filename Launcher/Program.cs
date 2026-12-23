using System.Diagnostics;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;

// Lanceur : le programme complet est embarqué dans cet exe, extrait une seule fois, puis démarré.
static class Program
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    static void Main(string[] args)
    {
        try
        {
            var asm = Assembly.GetExecutingAssembly();
            string version = asm.ManifestModule.ModuleVersionId.ToString("N")[..12];
            string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "RamOptimizer", "app");
            string dir = Path.Combine(root, version), marker = Path.Combine(dir, ".ok"), exe = Path.Combine(dir, "RamOptimizer.exe");

            if (!File.Exists(marker))
            {
                if (Directory.Exists(root))
                    foreach (var old in Directory.GetDirectories(root))
                        try { Directory.Delete(old, true); } catch { /* ancienne version encore ouverte : ignorée */ }
                Directory.CreateDirectory(dir);
                using var payload = asm.GetManifestResourceStream("payload.zip") ?? throw new InvalidOperationException("Contenu manquant dans l'exécutable.");
                using var zip = new ZipArchive(payload);
                zip.ExtractToDirectory(dir, true);
                File.WriteAllText(marker, version);
            }

            var psi = new ProcessStartInfo(exe) { UseShellExecute = false, WorkingDirectory = dir };
            foreach (var a in args) psi.ArgumentList.Add(a);
            psi.Environment["RAMOPT_LAUNCHER"] = Environment.ProcessPath ?? "";
            Process.Start(psi);
        }
        catch (Exception e)
        {
            MessageBoxW(IntPtr.Zero, "Impossible de démarrer RAM Optimizer :\n\n" + e.Message, "RAM Optimizer", 0x10);
        }
    }
}
