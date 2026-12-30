namespace RamOptimizer;

/// <summary>Surveille la batterie : changement de plan secteur/batterie, batterie faible, rappel de charge.</summary>
public static class PowerMonitor
{
    static Timer? _timer;
    static bool? _lastAc;
    static bool _lowWarned, _fullWarned;

    public static event Action<string>? Notice;

    public static void Start() => _timer ??= new Timer(_ => Tick(), null, TimeSpan.FromSeconds(3), TimeSpan.FromSeconds(10));
    public static void Stop() { _timer?.Dispose(); _timer = null; }

    /// <summary>Applique tout de suite le plan prévu pour l'état actuel (secteur ou batterie).</summary>
    public static bool ApplyPlanNow(bool ac)
    {
        var guid = ac ? Settings.Current.PlanAc : Settings.Current.PlanBattery;
        return guid != "" && BatteryInfo.SetPlan(guid);
    }

    static void Tick()
    {
        try
        {
            var b = BatteryInfo.Read();
            if (!b.HasBattery) return;
            var s = Settings.Current;
            if (_lastAc != b.AcOnline)
            {
                if (s.AutoPlan) ApplyPlanNow(b.AcOnline);
                if (_lastAc != null) { _lowWarned = false; _fullWarned = false; }  // nouvel état : on réarme les rappels
                _lastAc = b.AcOnline;
            }
            if (s.LowAlert && !b.AcOnline && b.Percent <= s.LowLimit && !_lowWarned)
            {
                _lowWarned = true;
                Notice?.Invoke($"Batterie à {b.Percent} %. Branchez le chargeur ou enregistrez votre travail.");
            }
            if (s.ChargeAlert && b.AcOnline && b.Percent >= s.ChargeLimit && !_fullWarned)
            {
                _fullWarned = true;
                Notice?.Invoke($"Batterie chargée à {b.Percent} %. Débrancher le chargeur ménage la batterie : les cycles de charge à 100 % l'usent plus vite.");
            }
            if (b.Percent < s.LowLimit + 5) _lowWarned = _lowWarned && !b.AcOnline;
        }
        catch { }
    }
}
