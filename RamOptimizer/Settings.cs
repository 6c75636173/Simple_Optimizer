using System.Text.Json;

namespace RamOptimizer;

/// <summary>Réglages enregistrés dans %APPDATA%\RamOptimizer\settings_winui.json.</summary>
public sealed class Settings
{
    public string Theme { get; set; } = "system";   // system | light | dark
    public string Backdrop { get; set; } = "mica";  // mica | acrylic

    static readonly string PathFile = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "RamOptimizer", "settings_winui.json");

    public static Settings Current { get; private set; } = Load();

    static Settings Load()
    {
        try { return JsonSerializer.Deserialize<Settings>(File.ReadAllText(PathFile)) ?? new(); }
        catch { return new(); }
    }

    public void Save()
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(PathFile)!);
            File.WriteAllText(PathFile, JsonSerializer.Serialize(this));
        }
        catch { /* réglage non enregistré : sans conséquence */ }
    }
}
