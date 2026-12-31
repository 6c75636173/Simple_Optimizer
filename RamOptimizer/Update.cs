using System.Net.Http;
using System.Reflection;
using System.Text.Json;

namespace RamOptimizer;

/// <summary>Vérifie la dernière version publiée sur GitHub (Releases) ; l'installation reste manuelle.</summary>
public static class Updater
{
    /// <summary>Dépôt GitHub qui publie les versions.</summary>
    const string Repo = "6c75636173/Simple_Optimizer";

    public static Version Current => Assembly.GetExecutingAssembly().GetName().Version ?? new Version(1, 0, 0);

    public static async Task<(bool Newer, string Tag, string Url)> CheckAsync()
    {
        using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(15) };
        http.DefaultRequestHeaders.UserAgent.ParseAdd("RamOptimizer-Updater");
        var json = await http.GetStringAsync($"https://api.github.com/repos/{Repo}/releases/latest");
        using var doc = JsonDocument.Parse(json);
        string tag = doc.RootElement.GetProperty("tag_name").GetString() ?? "";
        string url = doc.RootElement.GetProperty("html_url").GetString() ?? "";
        bool newer = Version.TryParse(tag.TrimStart('v', 'V'), out var v) && v > Current;
        return (newer, tag, url);
    }
}
