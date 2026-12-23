using System.Runtime.InteropServices;
using WinRT.Interop;

namespace RamOptimizer;

/// <summary>Icône de la zone de notification : ouvrir, quitter, notifications de surchauffe.</summary>
public static class Tray
{
    const uint WM_TRAY = 0x8001;
    const int NIM_ADD = 0, NIM_MODIFY = 1, NIM_DELETE = 2;
    const uint NIF_MESSAGE = 1, NIF_ICON = 2, NIF_TIP = 4, NIF_INFO = 0x10;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct NOTIFYICONDATA
    {
        public int cbSize; public IntPtr hWnd; public uint uID, uFlags, uCallbackMessage; public IntPtr hIcon;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string szTip;
        public uint dwState, dwStateMask;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string szInfo;
        public uint uTimeout;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string szInfoTitle;
        public uint dwInfoFlags; public Guid guidItem; public IntPtr hBalloonIcon;
    }

    delegate IntPtr SubclassProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam, UIntPtr id, UIntPtr data);

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)] static extern bool Shell_NotifyIconW(int msg, ref NOTIFYICONDATA d);
    [DllImport("comctl32.dll")] static extern bool SetWindowSubclass(IntPtr h, SubclassProc p, UIntPtr id, UIntPtr data);
    [DllImport("comctl32.dll")] static extern IntPtr DefSubclassProc(IntPtr h, uint m, IntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr LoadImageW(IntPtr inst, string name, uint type, int cx, int cy, uint flags);
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int i);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern uint RegisterWindowMessageW(string s);
    [DllImport("user32.dll")] static extern IntPtr CreatePopupMenu();
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern bool AppendMenuW(IntPtr m, uint flags, UIntPtr id, string text);
    [DllImport("user32.dll")] static extern int TrackPopupMenu(IntPtr m, uint flags, int x, int y, int r, IntPtr h, IntPtr rc);
    [DllImport("user32.dll")] static extern bool DestroyMenu(IntPtr m);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out (int X, int Y) p);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);

    static IntPtr _hwnd, _icon;
    static uint _taskbarCreated;
    static SubclassProc? _proc;  // doit rester référencé

    public static event Action? OpenRequested;
    public static event Action? QuitRequested;

    static NOTIFYICONDATA Data() => new()
    {
        cbSize = Marshal.SizeOf<NOTIFYICONDATA>(), hWnd = _hwnd, uID = 1, szTip = "RAM Optimizer", szInfo = "", szInfoTitle = ""
    };

    static void Add()
    {
        var d = Data();
        d.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP; d.uCallbackMessage = WM_TRAY; d.hIcon = _icon;
        Shell_NotifyIconW(NIM_ADD, ref d);
    }

    public static void Init(Microsoft.UI.Xaml.Window window)
    {
        _hwnd = WindowNative.GetWindowHandle(window);
        int size = GetSystemMetrics(49);  // SM_CXSMICON
        _icon = LoadImageW(IntPtr.Zero, Path.Combine(AppContext.BaseDirectory, "Assets", "app.ico"), 1, size, size, 0x10);
        _taskbarCreated = RegisterWindowMessageW("TaskbarCreated");
        _proc = WndProc;
        SetWindowSubclass(_hwnd, _proc, (UIntPtr)1, UIntPtr.Zero);
        Add();
    }

    static IntPtr WndProc(IntPtr h, uint msg, IntPtr w, IntPtr l, UIntPtr id, UIntPtr data)
    {
        if (msg == _taskbarCreated) Add();  // l'Explorateur a redémarré
        else if (msg == WM_TRAY)
        {
            uint ev = (uint)((long)l & 0xFFFF);
            if (ev is 0x202 or 0x203) OpenRequested?.Invoke();  // clic gauche / double-clic
            else if (ev == 0x205) Menu();                        // clic droit
        }
        return DefSubclassProc(h, msg, w, l);
    }

    static void Menu()
    {
        var m = CreatePopupMenu();
        AppendMenuW(m, 0, (UIntPtr)1, "Ouvrir RAM Optimizer");
        AppendMenuW(m, 0, (UIntPtr)2, "Quitter");
        GetCursorPos(out var p);
        SetForegroundWindow(_hwnd);
        int cmd = TrackPopupMenu(m, 0x100 | 0x2 | 0x20, p.X, p.Y, 0, _hwnd, IntPtr.Zero);  // RETURNCMD | RIGHTBUTTON | BOTTOMALIGN
        DestroyMenu(m);
        if (cmd == 1) OpenRequested?.Invoke(); else if (cmd == 2) QuitRequested?.Invoke();
    }

    public static void Balloon(string title, string text)
    {
        var d = Data();
        d.uFlags = NIF_INFO; d.szInfoTitle = title; d.szInfo = text.Length > 250 ? text[..250] : text; d.dwInfoFlags = 2;  // NIIF_WARNING
        Shell_NotifyIconW(NIM_MODIFY, ref d);
    }

    public static void Remove()
    {
        var d = Data();
        Shell_NotifyIconW(NIM_DELETE, ref d);
    }
}
