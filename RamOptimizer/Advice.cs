namespace RamOptimizer;

public sealed record Tip(string Sev, string Title, string Text, string Page);

/// <summary>Conseils personnalisés à partir de l'historique, du démarrage, des disques, des journaux, de la batterie et des températures.</summary>
public static class Advice
{
    public static List<Tip> Build()
    {
        var tips = new List<Tip>();
        var s = Settings.Current;

        var h = History.Since(TimeSpan.FromHours(6));
        if (h.Count >= 5 && h.Average(x => x.Ram) >= 80)
        {
            var heavy = h.Where(x => x.Ram >= 85 && History.Browsers.ContainsKey(x.Top)).GroupBy(x => x.Top).OrderByDescending(g => g.Count()).FirstOrDefault();
            string text = $"La mémoire est utilisée à {h.Average(x => x.Ram):0} % en moyenne depuis 6 h (pic : {h.Max(x => x.Ram):0} %). ";
            text += heavy != null ? $"{History.Browsers[heavy.Key]} est souvent le plus gros consommateur. {History.BrowserTips[heavy.Key]}"
                                  : "Fermez les programmes inutilisés, ou activez la libération automatique. Si cela reste fréquent, ajouter de la RAM est la vraie solution.";
            tips.Add(new("warn", "Mémoire souvent saturée", text, "memory"));
        }

        try
        {
            int opt = StartupApps.Collect(s.SvcOrig, s.Profile).Count(e => e.Enabled && e.Hint == "Optionnel");
            if (opt >= 3) tips.Add(new("warn", "Programmes inutiles au démarrage", $"{opt} programmes optionnels se lancent avec Windows. Les désactiver accélère le démarrage et libère de la mémoire.", "startup"));
        }
        catch { }

        foreach (var d in Diagnostics.Disks().Where(d => d.Sev != "ok"))
            tips.Add(new(d.Sev, $"Disque {d.Mount} presque plein", $"Il reste {Fmt.Size(d.Free)} ({d.FreePct:0} %). Lancez un nettoyage, puis cherchez les gros fichiers.", "disk"));

        try
        {
            var ev = Diagnostics.ScanEvents(30);
            if (ev.Sev != "ok")
                tips.Add(new(ev.Sev, "Stabilité : " + ev.Verdict.ToLowerInvariant(),
                    string.Join(", ", ev.Counts.Where(c => c.Key != "app" && c.Key != "hang" && c.Key != "service").Select(c => $"{c.Value} × {c.Key}")) + " sur 30 jours. Ouvrez le diagnostic pour le détail et les pistes.", "diagnostic"));
            else if (ev.Apps.Count > 0 && ev.Apps[0].N >= 5)
                tips.Add(new("warn", "Une application plante souvent", $"{ev.Apps[0].Name} a planté {ev.Apps[0].N} fois en 30 jours : mettez-la à jour ou réinstallez-la.", "diagnostic"));
        }
        catch { }

        try
        {
            var b = BatteryInfo.Read();
            if (b.HasBattery && b.HealthPercent is double hp && hp < 70)
                tips.Add(new(hp < 50 ? "bad" : "warn", "Batterie usée", $"Elle ne conserve plus que {hp:0} % de sa capacité d'origine : l'autonomie est réduite. Évitez de la laisser à 100 % ou à 0 %.", "battery"));
        }
        catch { }

        var temps = Sensors.History();
        if (temps.Any(t => t.Cpu >= s.CpuLimit - 5 || t.Gpu >= s.GpuLimit - 5))
            tips.Add(new("warn", "Le PC chauffe", "Les températures ont frôlé le seuil d'alerte ces dernières minutes. Dégagez les entrées d'air, nettoyez les ventilateurs, et posez le portable sur une surface dure.", "temp"));

        try
        {
            int removable = Apps.List().Count(a => a.Risk == "safe");
            if (removable >= 5) tips.Add(new("ok", "Applications inutiles", $"{removable} applications préinstallées peu utiles peuvent être retirées (et restaurées au besoin).", "apps"));
        }
        catch { }

        int todo = Tweak.LoadAll().Count(t => t.Visible(s.Profile) && t.Recommended(s.Profile) && t.State() == false);
        if (todo >= 5) tips.Add(new("ok", "Réglages recommandés", $"{todo} réglages recommandés ne sont pas appliqués. Créez un point de restauration avant.", "tweaks"));

        if (tips.Count == 0) tips.Add(new("ok", "Tout va bien", "Aucun problème repéré : mémoire, disques, stabilité, batterie et températures sont corrects.", ""));
        return tips.OrderByDescending(t => t.Sev == "bad").ThenByDescending(t => t.Sev == "warn").ToList();
    }
}
