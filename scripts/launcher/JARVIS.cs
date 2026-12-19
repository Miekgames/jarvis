// JARVIS.exe: opens JARVIS (2.4).
//
// Made on your own PC by scripts/build_exe.py, with the C# compiler that comes with Windows, so nothing is
// downloaded and there is nothing in it you can't read here. It holds no keys and knows no passwords.
//
//   JARVIS.exe            start JARVIS if it isn't running, wake it, and show it
//   JARVIS.exe --voice    the same, after "wake up, Jarvis" (backend/voice/wake_listener.py)
//   JARVIS.exe --plan f   write what it would do to the file f, and do nothing (for the tests)
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.IO;
using System.Net;
using System.Net.NetworkInformation;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

static class Program
{
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool AllowSetForegroundWindow(int processId);
    [DllImport("user32.dll")] static extern void mouse_event(uint flags, int x, int y, uint data, UIntPtr extra);

    [STAThread]
    static int Main(string[] args)
    {
        bool voice = Array.IndexOf(args, "--voice") >= 0;
        Home home = Home.Find();
        int plan = Array.IndexOf(args, "--plan");
        if (plan >= 0)
        {
            if (plan + 1 >= args.Length) return 2;         // no file to write to: still do nothing, never start
            File.WriteAllText(args[plan + 1], home == null ? "no JARVIS folder" : home.Plan(), new UTF8Encoding(false));
            return 0;
        }
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        if (home == null)
        {
            MessageBox.Show("JARVIS.exe can't find JARVIS. Keep it in the JARVIS folder, next to start.bat, and make a shortcut to it "
                            + "if you want it somewhere else.", "JARVIS", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return 1;
        }
        bool first;
        using (new Mutex(true, "JARVIS-launcher-" + home.Port, out first))
        {
            if (!first) return 0;                          // one is already opening it
            if (voice) { mouse_event(1, 1, 0, 0, UIntPtr.Zero); mouse_event(1, -1, 0, 0, UIntPtr.Zero); }   // the monitor on
            AllowSetForegroundWindow(-1);                  // JARVIS may bring its own window forward
            if (home.Answers())
            {
                home.Show(voice);
                return 0;
            }
            Application.Run(new Splash(home, voice));
        }
        return 0;
    }
}

/// The JARVIS folder: where it is, its port, and how to start it.
class Home
{
    public readonly string Root;
    public readonly int Port;

    Home(string root)
    {
        Root = root;
        Port = 8000;
        int port;
        if (int.TryParse(Setting("JARVIS_PORT"), out port) && port > 0 && port < 65536) Port = port;
    }

    public string Url { get { return "http://127.0.0.1:" + Port; } }
    public string Log { get { return Path.Combine(Root, "data", "logs", "backend.log"); } }

    public static Home Find()
    {
        string here = AppDomain.CurrentDomain.BaseDirectory;
        foreach (string folder in new[] { here, Path.GetDirectoryName(here.TrimEnd('\\')), BuiltFor.Root })
            if (!string.IsNullOrEmpty(folder) && File.Exists(Path.Combine(folder, "scripts", "autostart.py"))
                && Directory.Exists(Path.Combine(folder, "backend")))
                return new Home(folder.TrimEnd('\\'));
        return null;
    }

    /// One line of the .env. Only the port is ever asked for.
    string Setting(string name)
    {
        try
        {
            foreach (string line in File.ReadAllLines(Path.Combine(Root, ".env")))
            {
                string text = line.Trim();
                int at = text.IndexOf('=');
                if (at > 0 && !text.StartsWith("#") && text.Substring(0, at).Trim() == name)
                    return text.Substring(at + 1).Trim().Trim('"', '\'');
            }
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        return "";
    }

    /// The Python JARVIS was set up with, without a console window. Null when it was never set up.
    public string Python()
    {
        string own = Path.Combine(Root, ".venv", "Scripts", "pythonw.exe");
        if (File.Exists(own)) return own;
        try
        {
            string stamp = File.ReadAllText(Path.Combine(Root, ".install-stamp.json"));
            foreach (Match match in Regex.Matches(stamp, "\"((?:[^\"\\\\]|\\\\.)*python[\\w.]*\\.exe)\"\\s*:", RegexOptions.IgnoreCase))
            {
                string python = Regex.Unescape(match.Groups[1].Value);
                string windowless = Path.Combine(Path.GetDirectoryName(python), "pythonw.exe");
                if (File.Exists(windowless)) return windowless;
                if (File.Exists(python)) return python;
            }
        }
        catch (Exception) { }
        return null;
    }

    public bool Built { get { return File.Exists(Path.Combine(Root, "frontend", "dist", "index.html")); } }

    public string Plan()
    {
        string python = Python();
        return "root=" + Root + "\nport=" + Port + "\npython=" + (python ?? "") + "\nbuilt=" + Built
            + "\nrunning=" + Answers() + "\nstart=" + (python != null && Built ? "autostart" : "start.bat") + "\n";
    }

    bool PortOpen()
    {
        foreach (IPEndPoint end in IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners())
            if (end.Port == Port) return true;
        return false;
    }

    /// Is JARVIS up and done starting?
    public bool Answers()
    {
        if (!PortOpen()) return false;
        try
        {
            using (WebResponse answer = Ask("/api/health", null, 4000))
            using (StreamReader reader = new StreamReader(answer.GetResponseStream()))
            {
                string text = reader.ReadToEnd();
                return text.Contains("\"jarvis\"") && !Regex.IsMatch(text, "\"ok\"\\s*:\\s*false");
            }
        }
        catch (Exception) { return false; }
    }

    /// Ask JARVIS to wake and to come to the screen; an older one just gets its page opened.
    public void Show(bool voice)
    {
        try { using (Ask("/api/launcher/show", "{\"source\":\"" + (voice ? "voice" : "exe") + "\"}", 20000)) { } }
        catch (WebException problem)
        {
            if (problem.Status != WebExceptionStatus.Timeout) Process.Start(Url);
        }
    }

    WebResponse Ask(string path, string body, int timeout)
    {
        HttpWebRequest request = (HttpWebRequest)WebRequest.Create(Url + path);
        request.Proxy = null;                              // this PC only
        request.Timeout = timeout;
        request.Headers["X-JARVIS-Launcher"] = "1";
        if (body != null)
        {
            byte[] bytes = Encoding.UTF8.GetBytes(body);
            request.Method = "POST";
            request.ContentType = "application/json";
            using (Stream stream = request.GetRequestStream()) stream.Write(bytes, 0, bytes.Length);
        }
        return request.GetResponse();
    }

    /// Start it the way signing in to Windows does. Null when start.bat has to set it up first (in its own window).
    public Process Start(out bool setup)
    {
        string python = Python();
        setup = python == null || !Built;
        ProcessStartInfo info = setup
            ? new ProcessStartInfo(Path.Combine(Root, "start.bat")) { UseShellExecute = true }
            : new ProcessStartInfo(python, "\"" + Path.Combine(Root, "scripts", "autostart.py") + "\" run --delay 0 --no-open")
              { UseShellExecute = false, CreateNoWindow = true };
        info.WorkingDirectory = Root;
        return Process.Start(info);
    }
}

/// What you see while JARVIS starts: the core assembling, and what is really happening.
class Splash : Form
{
    const int Size0 = 460;
    const double GiveUpAfter = 300;
    static readonly Color Back = Color.FromArgb(4, 7, 13), Blue = Color.FromArgb(52, 158, 255), Ice = Color.FromArgb(190, 226, 255);

    readonly Home home;
    readonly bool voice;
    readonly Stopwatch clock = Stopwatch.StartNew();
    readonly System.Windows.Forms.Timer tick = new System.Windows.Forms.Timer();
    readonly float scale;
    volatile string status = "Starting";
    volatile bool ready, failed;
    double readyAt = -1;

    public Splash(Home home, bool voice)
    {
        this.home = home;
        this.voice = voice;
        using (Graphics g = CreateGraphics()) scale = g.DpiX / 96f;
        int size = (int)(Size0 * scale);
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(size, size);
        BackColor = Back;
        DoubleBuffered = true;
        Text = "JARVIS is waking up";
        Opacity = 0;
        using (GraphicsPath round = new GraphicsPath()) { round.AddEllipse(1, 1, size - 2, size - 2); Region = new Region(round); }
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
        tick.Interval = 16;
        tick.Tick += delegate { Step(); };
        KeyPreview = true;
        KeyDown += delegate(object s, KeyEventArgs e) { if (e.KeyCode == Keys.Escape) Close(); };   // JARVIS carries on starting
        MouseClick += delegate(object s, MouseEventArgs e) { if (failed) { OpenLog(); Close(); } };
        Shown += delegate { tick.Start(); new Thread(Work) { IsBackground = true }.Start(); };
    }

    void Work()
    {
        try
        {
            bool setup;
            Process process = home.Start(out setup);
            while (clock.Elapsed.TotalSeconds < (setup ? 1800 : GiveUpAfter))
            {
                if (home.Answers())
                {
                    status = "Opening";
                    home.Show(voice);
                    ready = true;
                    return;
                }
                status = setup ? "Setting up in the other window" : clock.Elapsed.TotalSeconds < 4 ? "Starting" : "Waking up  " + (int)clock.Elapsed.TotalSeconds + "s";
                // It ended without ever answering. (Code 0: another one was already looking after JARVIS.)
                if (!setup && process != null && process.HasExited && process.ExitCode != 0) break;
                Thread.Sleep(400);
            }
        }
        catch (Exception) { }
        status = "JARVIS didn't start. Click to see why";
        failed = true;
    }

    void OpenLog()
    {
        try { if (File.Exists(home.Log)) Process.Start("notepad.exe", "\"" + home.Log + "\""); } catch (Exception) { }
    }

    void Step()
    {
        double now = clock.Elapsed.TotalSeconds;
        if (ready && readyAt < 0) readyAt = Math.Max(now, 1.6);       // long enough to see it assemble
        if (readyAt >= 0 && now > readyAt + 0.9) { Close(); return; }
        Opacity = readyAt >= 0 && now > readyAt + 0.4 ? Math.Max(0, 1 - (now - readyAt - 0.4) / 0.5) : Math.Min(0.97, now / 0.35);
        Invalidate();
    }

    static double Ease(double t) { t = Math.Max(0, Math.Min(1, t)); return 1 - Math.Pow(1 - t, 4); }

    protected override void OnPaint(PaintEventArgs e)
    {
        double now = clock.Elapsed.TotalSeconds;
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
        g.TranslateTransform(ClientSize.Width / 2f, ClientSize.Height / 2f);
        g.ScaleTransform(scale, scale);

        using (GraphicsPath glow = new GraphicsPath())
        {
            glow.AddEllipse(-225, -225, 450, 450);
            using (PathGradientBrush brush = new PathGradientBrush(glow))
            {
                brush.CenterColor = Color.FromArgb((int)(64 + 18 * Math.Sin(now * 2)), Blue);
                brush.SurroundColors = new[] { Color.FromArgb(0, Blue) };
                g.FillPath(brush, glow);
            }
        }
        using (Pen rim = new Pen(Color.FromArgb(90, Blue), 1.5f)) g.DrawEllipse(rim, -227, -227, 454, 454);

        // The rings fly in, one after another, and keep turning.
        double a = Ease(now / 1.1), b = Ease((now - 0.15) / 1.1), c = Ease((now - 0.3) / 1.1);
        Ticks(g, 186 + (1 - a) * 90, now * 9 + (1 - a) * 200, a);
        Thick(g, 140 + (1 - b) * 130, -now * 26 - (1 - b) * 300, b);
        Arcs(g, 108 * (0.3 + 0.7 * c), now * 60, c);
        Hexagon(g, 46 * c, now * 22, c);
        float dot = (float)(11 + 2.5 * Math.Sin(now * 4));
        using (SolidBrush core = new SolidBrush(Blue)) g.FillEllipse(core, -dot, -dot, dot * 2, dot * 2);
        if (readyAt >= 0)                                  // the same wave the screen opens with
        {
            double w = Math.Max(0, (now - readyAt) / 0.8);
            float r = (float)(40 + 220 * Ease(w));
            using (Pen wave = new Pen(Color.FromArgb((int)(255 * Math.Max(0, 1 - w)), Ice), 3)) g.DrawEllipse(wave, -r, -r, r * 2, r * 2);
        }

        using (StringFormat middle = new StringFormat { Alignment = StringAlignment.Center })
        using (Font name = new Font("Consolas", 13, FontStyle.Bold, GraphicsUnit.Pixel))
        using (Font small = new Font("Segoe UI", 12.5f, FontStyle.Regular, GraphicsUnit.Pixel))
        using (SolidBrush ice = new SolidBrush(Color.FromArgb((int)(255 * c), Ice)))
        using (SolidBrush soft = new SolidBrush(Color.FromArgb((int)(200 * c), Ice)))
        {
            g.DrawString("J A R V I S", name, ice, 0, 62, middle);
            g.DrawString(status, small, soft, 0, 82, middle);
        }
    }

    static void Ticks(Graphics g, double radius, double turn, double shown)
    {
        using (Pen fine = new Pen(Color.FromArgb((int)(110 * shown), Ice), 1f))
        using (Pen bold = new Pen(Color.FromArgb((int)(210 * shown), Ice), 1.8f))
            for (int i = 0; i < 120; i++)
            {
                double at = (i * 3 + turn) * Math.PI / 180, inner = radius - (i % 10 == 0 ? 11 : 5);
                g.DrawLine(i % 10 == 0 ? bold : fine, (float)(Math.Cos(at) * inner), (float)(Math.Sin(at) * inner),
                           (float)(Math.Cos(at) * radius), (float)(Math.Sin(at) * radius));
            }
    }

    static void Thick(Graphics g, double radius, double turn, double shown)
    {
        float r = (float)radius;
        float[] gaps = { 0, 78, 160, 236, 305 };
        for (int width = 22; width >= 10; width -= 6)
            using (Pen pen = new Pen(Color.FromArgb((int)((width == 10 ? 255 : 46) * shown), Blue), width))
                for (int i = 0; i < gaps.Length; i++)
                {
                    float end = i + 1 < gaps.Length ? gaps[i + 1] : 360;
                    g.DrawArc(pen, -r, -r, r * 2, r * 2, (float)(turn + gaps[i]), end - gaps[i] - 5);
                }
        using (Pen light = new Pen(Color.FromArgb((int)(190 * shown), Ice), 2))
            for (int i = 0; i < gaps.Length; i++)
            {
                float end = i + 1 < gaps.Length ? gaps[i + 1] : 360;
                g.DrawArc(light, -r, -r, r * 2, r * 2, (float)(turn + gaps[i]), end - gaps[i] - 5);
            }
    }

    static void Arcs(Graphics g, double radius, double turn, double shown)
    {
        float r = (float)Math.Max(1, radius);
        using (Pen pen = new Pen(Color.FromArgb((int)(170 * shown), Blue), 1.5f))
        {
            g.DrawArc(pen, -r, -r, r * 2, r * 2, (float)turn, 80);
            g.DrawArc(pen, -r, -r, r * 2, r * 2, (float)turn + 180, 50);
            r *= 0.78f;
            g.DrawArc(pen, -r, -r, r * 2, r * 2, (float)-turn * 1.4f, 110);
        }
    }

    static void Hexagon(Graphics g, double radius, double turn, double shown)
    {
        if (radius < 1) return;
        PointF[] points = new PointF[6];
        for (int i = 0; i < 6; i++)
        {
            double at = (i * 60 + turn) * Math.PI / 180;
            points[i] = new PointF((float)(Math.Cos(at) * radius), (float)(Math.Sin(at) * radius));
        }
        using (Pen pen = new Pen(Color.FromArgb((int)(220 * shown), Ice), 2)) g.DrawPolygon(pen, points);
    }
}
