// bt-audio - reconnect paired Bluetooth audio devices from the command line.
//
// It asks the Bluetooth audio driver to (re)connect, using the same call the
// Windows Settings app makes: KSPROPERTY_ONESHOT_RECONNECT on the bthenum
// filter behind the audio endpoint (KSPROPSETID_BtAudio, via IKsControl).
// No admin rights needed; the link stays up after this process exits.
//
//   bt-audio.exe                     connect every paired BT audio device that is not connected
//   bt-audio.exe --action status     show state, exit 0 if any BT audio device is active
//   bt-audio.exe --action disconnect drop the connection
//   bt-audio.exe --mac AABBCCDDEEFF  limit to one device (upper or lower case)
//   bt-audio.exe --verbose           print what happens
//   bt-audio.exe --no-log            do not append to bt-audio.log next to the exe
//
// Exit codes: 0 = ok/connected, 1 = device found but not connected,
//             2 = unexpected error, 3 = no paired BT audio endpoint found.

using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using Microsoft.Win32;

static class Program
{
    const string RenderBase = @"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render";
    static readonly Guid PropSet = new Guid("7FA06C40-B8F6-4C7E-8556-E8C33A12E54D");
    const uint OneshotReconnect = 0;
    const uint OneshotDisconnect = 1;
    const uint KSPROPERTY_TYPE_GET = 0x1;
    const uint CLSCTX_ALL = 0x17;

    static bool verbose = true;
    static bool log = true;
    static string logPath;

    class Ep
    {
        public string Key;
        public int State;
        public string Mac;
        public bool IsA2dp;
        public List<string> FilterIds = new List<string>();
    }

    static int Main(string[] args)
    {
        string mac = null;
        string action = "auto";
        verbose = false;
        for (int i = 0; i < args.Length; i++)
        {
            string a = args[i];
            if (a == "--mac" && i + 1 < args.Length) mac = args[++i].ToUpperInvariant().Replace(":", "").Replace("-", "");
            else if (a == "--action" && i + 1 < args.Length) action = args[++i].ToLowerInvariant();
            else if (a == "--verbose" || a == "-v") verbose = true;
            else if (a == "--log") log = true;
            else if (a == "--no-log") log = false;
            else if (a == "--help" || a == "-h" || a == "/?") { Usage(); return 0; }
        }
        logPath = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "bt-audio.log");

        try
        {
            return Run(mac, action);
        }
        catch (Exception ex)
        {
            Say("ERROR " + ex.GetType().Name + ": " + ex.Message);
            return 2;
        }
    }

    static void Usage()
    {
        Console.WriteLine("bt-audio [--action auto|status|connect|disconnect] [--mac XXXXXXXXXXXX] [--verbose] [--no-log]");
    }

    static void Say(string s)
    {
        string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + s;
        if (verbose) Console.WriteLine(line);
        if (!log) return;
        try { File.AppendAllText(logPath, line + Environment.NewLine, Encoding.UTF8); } catch { }
    }

    static void Out(string s)
    {
        Console.WriteLine(s);
        if (!log) return;
        try { File.AppendAllText(logPath, s + Environment.NewLine, Encoding.UTF8); } catch { }
    }

    static int Run(string mac, string action)
    {
        var eps = Scan(mac);
        if (eps.Count == 0)
        {
            Say("no paired Bluetooth audio endpoint found" + (mac != null ? " for " + mac : ""));
            return 3;
        }

        var order = new List<string>();
        var groups = new Dictionary<string, List<Ep>>();
        foreach (var e in eps)
        {
            if (!groups.ContainsKey(e.Mac)) { groups[e.Mac] = new List<Ep>(); order.Add(e.Mac); }
            groups[e.Mac].Add(e);
        }

        if (action == "status")
        {
            bool anyActive = false;
            foreach (var d in order)
            {
                bool act = IsActive(groups[d]);
                if (act) anyActive = true;
                foreach (var e in groups[d])
                    Out(e.Mac + " " + (e.IsA2dp ? "a2dp" : "other") + " state=" + e.State + " (" + StateName(e.State) + ") " + e.Key);
            }
            return anyActive ? 0 : 1;
        }

        if (action == "disconnect")
        {
            int okd = SendOneshot(eps, OneshotDisconnect);
            Say("disconnect: driver accepted " + okd + " request(s)");
            return okd > 0 ? 0 : 4;
        }

        bool allOk = true;
        foreach (var d in order)
        {
            var dev = groups[d];
            if (IsActive(dev)) { Say(d + " already connected"); continue; }

            int ok = SendOneshot(dev, OneshotReconnect);
            Say(d + ": reconnect request accepted by " + ok + " filter(s)");
            if (ok == 0) { allOk = false; continue; }

            bool up = false;
            int waited = 0;
            for (int i = 0; i < 20; i++)
            {
                Thread.Sleep(700);
                waited += 700;
                if (IsActive(Scan(d))) { up = true; break; }
            }
            if (up) Say(d + " connected after " + (waited / 1000.0).ToString("0.0") + "s");
            else { Say(d + " NOT connected (waited " + (waited / 1000.0).ToString("0.0") + "s; device off or out of range?)"); allOk = false; }
        }
        return allOk ? 0 : 1;
    }

    static bool IsActive(List<Ep> dev)
    {
        foreach (var e in dev) if (e.IsA2dp && (e.State & 1) != 0) return true;
        return false;
    }

    static string StateName(int s)
    {
        if ((s & 1) != 0) return "active";
        if ((s & 2) != 0) return "disabled";
        if ((s & 4) != 0) return "not present";
        if ((s & 8) != 0) return "unplugged";
        return "unknown";
    }

    static readonly Regex MacRx = new Regex(@"([0-9a-f]{12})_c", RegexOptions.IgnoreCase);

    static List<Ep> Scan(string macOnly)
    {
        var list = new List<Ep>();
        using (var hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
        using (var root = hklm.OpenSubKey(RenderBase))
        {
            if (root == null) return list;
            foreach (string name in root.GetSubKeyNames())
            {
                RegistryKey k = root.OpenSubKey(name);
                if (k == null) continue;
                try
                {
                    RegistryKey pk = k.OpenSubKey("Properties");
                    if (pk == null) continue;
                    try
                    {
                        var ep = new Ep();
                        ep.Key = name;
                        object stv = k.GetValue("DeviceState");
                        ep.State = stv == null ? 0 : Convert.ToInt32(stv);
                        foreach (string vn in pk.GetValueNames())
                        {
                            string sv = pk.GetValue(vn) as string;
                            if (sv == null) continue;
                            // "{2}.\\?\bthenum#...#{6994ad04-...}\src" - the filter id of the driver behind the endpoint.
                            if (!sv.StartsWith(@"{2}.\\?\bth", StringComparison.OrdinalIgnoreCase)) continue;
                            string low = sv.ToLowerInvariant();
                            var m = MacRx.Match(low);
                            if (!m.Success) continue;
                            string mac = m.Groups[1].Value.ToUpperInvariant();
                            if (macOnly != null && mac != macOnly) continue;
                            ep.Mac = mac;
                            ep.FilterIds.Add(sv);
                            if (low.Contains("{0000110b")) ep.IsA2dp = true;
                        }
                        if (ep.Mac != null) list.Add(ep);
                    }
                    finally { pk.Close(); }
                }
                finally { k.Close(); }
            }
        }
        return list;
    }

    static int SendOneshot(List<Ep> eps, uint propId)
    {
        var ids = new List<string>();
        foreach (var e in eps)
            foreach (var f in e.FilterIds)
            {
                bool dup = false;
                foreach (var x in ids) if (string.Equals(x, f, StringComparison.OrdinalIgnoreCase)) { dup = true; break; }
                if (!dup) ids.Add(f);
            }

        int ok = 0;
        var en = (IMMDeviceEnumerator)new MMDeviceEnumeratorComObject();
        try
        {
            foreach (string filterId in ids)
            {
                IMMDevice filter;
                if (en.GetDevice(filterId, out filter) != 0 || filter == null) continue;
                try
                {
                    Guid iid = typeof(IKsControl).GUID;
                    object obj;
                    if (filter.Activate(ref iid, CLSCTX_ALL, IntPtr.Zero, out obj) != 0 || obj == null) continue;
                    try
                    {
                        var ks = (IKsControl)obj;
                        KSPROPERTY prop = new KSPROPERTY();
                        prop.Set = PropSet;
                        prop.Id = propId;
                        prop.Flags = KSPROPERTY_TYPE_GET;
                        uint returned;
                        int hr = ks.KsProperty(ref prop, (uint)Marshal.SizeOf(typeof(KSPROPERTY)), IntPtr.Zero, 0, out returned);
                        if (verbose) Say("  ks ..." + filterId.Substring(Math.Max(0, filterId.Length - 50)) + " hr=0x" + hr.ToString("X8"));
                        if (hr >= 0) ok++;
                    }
                    finally { Marshal.ReleaseComObject(obj); }
                }
                finally { if (filter != null) Marshal.ReleaseComObject(filter); }
            }
        }
        finally { Marshal.ReleaseComObject(en); }
        return ok;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct KSPROPERTY { public Guid Set; public uint Id; public uint Flags; }

    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    class MMDeviceEnumeratorComObject { }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator
    {
        [PreserveSig] int EnumAudioEndpoints(int dataFlow, uint dwStateMask, out IntPtr ppDevices);
        [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IntPtr ppEndpoint);
        [PreserveSig] int GetDevice([MarshalAs(UnmanagedType.LPWStr)] string pwstrId, out IMMDevice ppDevice);
        [PreserveSig] int RegisterEndpointNotificationCallback(IntPtr pClient);
        [PreserveSig] int UnregisterEndpointNotificationCallback(IntPtr pClient);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice
    {
        [PreserveSig] int Activate(ref Guid iid, uint dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
        [PreserveSig] int OpenPropertyStore(uint stgmAccess, out IntPtr ppProperties);
        [PreserveSig] int GetId([MarshalAs(UnmanagedType.LPWStr)] out string ppstrId);
        [PreserveSig] int GetState(out uint pdwState);
    }

    [ComImport, Guid("28F54685-06FD-11D2-B27A-00A0C9223196"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IKsControl
    {
        [PreserveSig] int KsProperty(ref KSPROPERTY Property, uint PropertyLength, IntPtr PropertyData, uint DataLength, out uint BytesReturned);
        [PreserveSig] int KsMethod(IntPtr Method, uint MethodLength, IntPtr MethodData, uint DataLength, out uint BytesReturned);
        [PreserveSig] int KsEvent(IntPtr Event, uint EventLength, IntPtr EventData, uint DataLength, out uint BytesReturned);
    }
}
