using System.Text.Json;

namespace RamOptimizer;

/// <summary>Réglages enregistrés dans %APPDATA%\RamOptimizer\settings_winui.json.</summary>
public sealed class Settings
{
    public int Version { get; set; } = 2;
    public string Theme { get; set; } = "system";    // system | light | dark
    public string Backdrop { get; set; } = "acrylic"; // acrylic | mica | none
    public string Profile { get; set; } = "user";    // user | dev
    public Dictionary<string, string> SvcOrig { get; set; } = new();

    public Dictionary<string, string> RemovedApps { get; set; } = new();  // applications supprimées : nom -> famille (pour les restaurer)

    public bool CloseToTray { get; set; } = true;    // la croix réduit dans la zone de notification

    public bool AutoFree { get; set; }               // libération automatique de la RAM
    public int AutoThreshold { get; set; } = 85;     // % de RAM utilisée qui déclenche la libération
    public int AutoCooldown { get; set; } = 120;     // secondes minimum entre deux libérations

    public bool AutoPlan { get; set; }               // plan d'alimentation selon secteur / batterie
    public string PlanAc { get; set; } = "";
    public string PlanBattery { get; set; } = "";
    public bool LowAlert { get; set; } = true;       // alerte batterie faible
    public int LowLimit { get; set; } = 20;
    public bool ChargeAlert { get; set; }            // rappel de débrancher à 80 %
    public int ChargeLimit { get; set; } = 80;
    public string UpdateRepo { get; set; } = "";     // « propriétaire/dépôt » GitHub pour la vérification des mises à jour

    public bool Alerts { get; set; } = true;         // alerte de température
    public int CpuLimit { get; set; } = 90;
    public int GpuLimit { get; set; } = 85;

    static readonly string PathFile = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "RamOptimizer", "settings_winui.json");

    public static Settings Current { get; private set; } = Load();

    static Settings Load()
    {
        try
        {
            var s = JsonSerializer.Deserialize<Settings>(File.ReadAllText(PathFile)) ?? new();
            if (s.Version < 2) { s.Backdrop = "acrylic"; s.Version = 2; }  // nouveau rendu verre par défaut
            return s;
        }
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
