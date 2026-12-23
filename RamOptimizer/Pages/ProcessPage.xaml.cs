using System.Diagnostics;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace RamOptimizer.Pages;

public sealed partial class ProcessPage : Page
{
    readonly DispatcherTimer _timer = new() { Interval = TimeSpan.FromSeconds(3) };
    bool _busy;

    public ProcessPage()
    {
        InitializeComponent();
        SortBox.SelectedIndex = 0; PrioBox.SelectedIndex = 2;
        _timer.Tick += async (_, _) => await Refresh();
        Loaded += async (_, _) => { await Refresh(); _timer.Start(); };
        Unloaded += (_, _) => _timer.Stop();
    }

    async Task Refresh()
    {
        if (_busy) return;
        _busy = true;
        int? keep = (List.SelectedItem as ProcItem)?.Pid;
        var items = await Task.Run(Processes.Snapshot);
        var sorted = (SortBox.SelectedIndex == 1 ? items.OrderByDescending(i => i.Cpu) : items.OrderByDescending(i => i.Ram)).Take(80).ToList();
        List.ItemsSource = sorted;
        if (keep != null) List.SelectedItem = sorted.FirstOrDefault(i => i.Pid == keep);
        _busy = false;
    }

    async void Sort_Changed(object sender, SelectionChangedEventArgs e) { if (IsLoaded) await Refresh(); }

    async void Kill_Click(object sender, RoutedEventArgs e)
    {
        if (List.SelectedItem is not ProcItem it) { Status.Text = "Sélectionnez d'abord un processus."; return; }
        if (!Processes.CanKill(it.Name)) { await Ui.Ask(XamlRoot, "Refusé", $"« {it.Name} » est indispensable à Windows ou à cette application.", false); return; }
        if (!await Ui.Ask(XamlRoot, "Terminer le processus", $"Terminer « {it.Name} » (PID {it.Pid}) ? Le travail non enregistré sera perdu.")) return;
        try { Processes.Kill(it.Pid); Status.Text = $"« {it.Name} » terminé."; }
        catch (Exception ex) { Status.Text = "Impossible : " + ex.Message; }
        await Refresh();
    }

    async void Priority_Click(object sender, RoutedEventArgs e)
    {
        if (List.SelectedItem is not ProcItem it) { Status.Text = "Sélectionnez d'abord un processus."; return; }
        if (!Processes.CanKill(it.Name)) { Status.Text = "La priorité de ce processus système ne se modifie pas."; return; }
        var c = Enum.Parse<ProcessPriorityClass>((string)((ComboBoxItem)PrioBox.SelectedItem).Tag);
        try { Processes.SetPriority(it.Pid, c); Status.Text = $"Priorité de « {it.Name} » : {Processes.PriorityText(c)} (jusqu'à sa fermeture)."; }
        catch (Exception ex) { Status.Text = "Impossible : " + ex.Message; }
        await Refresh();
    }
}
