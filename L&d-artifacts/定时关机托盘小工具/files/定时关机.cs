using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

namespace ShutdownTrayApp
{
    internal static class Native
    {
        [DllImport("user32.dll")]
        public static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        public static extern bool DestroyIcon(IntPtr hIcon);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int RegisterWindowMessage(string lpString);

        [StructLayout(LayoutKind.Sequential)]
        public struct RECT { public int Left, Top, Right, Bottom; }

        [StructLayout(LayoutKind.Sequential)]
        public struct NOTIFYICONIDENTIFIER
        {
            public int cbSize;
            public IntPtr hWnd;
            public uint uID;
            public Guid guidItem;
        }

        [DllImport("shell32.dll")]
        public static extern int Shell_NotifyIconGetRect(ref NOTIFYICONIDENTIFIER identifier, out RECT iconLocation);
    }

    internal static class Gfx
    {
        public static float DpiScale = 1f;

        public static float S(float v) { return v * DpiScale; }
        public static int Si(float v) { return (int)Math.Round(v * DpiScale); }
        public static Rectangle R(float x, float y, float w, float h) { return new Rectangle(Si(x), Si(y), Si(w), Si(h)); }
        public static RectangleF RF(float x, float y, float w, float h) { return new RectangleF(S(x), S(y), S(w), S(h)); }

        public static GraphicsPath RoundRect(RectangleF r, float radius)
        {
            GraphicsPath p = new GraphicsPath();
            float d = radius * 2f;
            if (d <= 0.01f) { p.AddRectangle(r); return p; }
            if (d > r.Width) d = r.Width;
            if (d > r.Height) d = r.Height;
            p.AddArc(r.X, r.Y, d, d, 180f, 90f);
            p.AddArc(r.Right - d, r.Y, d, d, 270f, 90f);
            p.AddArc(r.Right - d, r.Bottom - d, d, d, 0f, 90f);
            p.AddArc(r.X, r.Bottom - d, d, d, 90f, 90f);
            p.CloseFigure();
            return p;
        }

        public static void DrawString(Graphics g, string text, Font font, Color color, RectangleF rect, StringAlignment align, StringAlignment lineAlign)
        {
            using (SolidBrush br = new SolidBrush(color))
            using (StringFormat sf = new StringFormat(StringFormatFlags.NoWrap | StringFormatFlags.NoClip))
            {
                sf.Alignment = align;
                sf.LineAlignment = lineAlign;
                sf.Trimming = StringTrimming.EllipsisCharacter;
                TextRenderingHint old = g.TextRenderingHint;
                g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
                g.DrawString(text, font, br, rect, sf);
                g.TextRenderingHint = old;
            }
        }

        public static string FormatHMS(long totalSeconds)
        {
            if (totalSeconds < 0) totalSeconds = 0;
            long h = totalSeconds / 3600;
            long m = (totalSeconds % 3600) / 60;
            long s = totalSeconds % 60;
            return string.Format("{0:00}:{1:00}:{2:00}", h, m, s);
        }

        public static FontFamily PickFamily()
        {
            string[] candidates = new string[] { "Microsoft YaHei UI", "Microsoft YaHei", "SimHei", "Microsoft Sans Serif" };
            for (int i = 0; i < candidates.Length; i++)
            {
                try
                {
                    Font f = new Font(candidates[i], 12f);
                    if (string.Equals(f.Name, candidates[i], StringComparison.OrdinalIgnoreCase))
                    {
                        FontFamily ff = f.FontFamily;
                        f.Dispose();
                        return ff;
                    }
                    f.Dispose();
                }
                catch { }
            }
            return FontFamily.GenericSansSerif;
        }
    }

    internal static class PowerGlyph
    {
        public static void Draw(Graphics g, RectangleF r, Color color)
        {
            SmoothingMode old = g.SmoothingMode;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            float cx = r.X + r.Width / 2f;
            float cy = r.Y + r.Height / 2f;
            float rad = r.Width * 0.34f;
            float thick = Math.Max(2f * Gfx.DpiScale, r.Width * 0.115f);
            using (Pen pen = new Pen(color, thick))
            {
                pen.StartCap = LineCap.Round;
                pen.EndCap = LineCap.Round;
                g.DrawArc(pen, cx - rad, cy - rad, rad * 2f, rad * 2f, -55f, 290f);
                g.DrawLine(pen, cx, cy - rad * 1.22f, cx, cy - rad * 0.06f);
            }
            g.SmoothingMode = old;
        }
    }

    internal static class TrayIconFactory
    {
        public static Icon Create()
        {
            using (Bitmap bmp = new Bitmap(32, 32, PixelFormat.Format32bppArgb))
            {
                using (Graphics g = Graphics.FromImage(bmp))
                {
                    g.SmoothingMode = SmoothingMode.AntiAlias;
                    g.Clear(Color.Transparent);
                    RectangleF r = new RectangleF(1.2f, 1.2f, 29.6f, 29.6f);
                    using (GraphicsPath path = Gfx.RoundRect(r, 8.5f))
                    {
                        using (LinearGradientBrush br = new LinearGradientBrush(new RectangleF(0, 0, 32, 32), Color.FromArgb(255, 98, 172, 255), Color.FromArgb(255, 46, 108, 245), 90f))
                            g.FillPath(br, path);
                        using (Pen pen = new Pen(Color.FromArgb(70, 255, 255, 255), 1.2f))
                            g.DrawPath(pen, path);
                    }
                    PowerGlyph.Draw(g, new RectangleF(7.5f, 7.5f, 17f, 17f), Color.White);
                }
                IntPtr h = bmp.GetHicon();
                try
                {
                    using (Icon tmp = Icon.FromHandle(h))
                    {
                        return (Icon)tmp.Clone();
                    }
                }
                finally
                {
                    Native.DestroyIcon(h);
                }
            }
        }
    }

    internal class FlatButton : Control
    {
        public int Radius = 10;
        public Color FillTop = Color.FromArgb(255, 255, 255);
        public Color FillBottom = Color.FromArgb(249, 250, 252);
        public Color HoverTop = Color.FromArgb(240, 246, 255);
        public Color HoverBottom = Color.FromArgb(232, 241, 255);
        public Color TextColor = Color.FromArgb(60, 70, 87);
        public Color HoverTextColor = Color.FromArgb(37, 99, 235);
        public Color DisabledTextColor = Color.FromArgb(185, 192, 203);
        public Color BorderColor = Color.Transparent;
        public Color HoverBorderColor = Color.Transparent;
        public Color DisabledFillTop = Color.FromArgb(248, 249, 251);
        public Color DisabledFillBottom = Color.FromArgb(245, 246, 249);
        public Color DisabledBorderColor = Color.FromArgb(234, 237, 242);

        private bool hover;
        private bool down;

        public FlatButton(Color parentBg)
        {
            BackColor = parentBg;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            SetStyle(ControlStyles.Selectable, false);
            TabStop = false;
            Cursor = Cursors.Hand;
        }

        protected override void OnMouseEnter(EventArgs e)
        {
            hover = true;
            Invalidate();
            base.OnMouseEnter(e);
        }

        protected override void OnMouseLeave(EventArgs e)
        {
            hover = false;
            down = false;
            Invalidate();
            base.OnMouseLeave(e);
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left) { down = true; Invalidate(); }
            base.OnMouseDown(e);
        }

        protected override void OnMouseUp(MouseEventArgs e)
        {
            if (down) { down = false; Invalidate(); }
            base.OnMouseUp(e);
        }

        protected override void OnEnabledChanged(EventArgs e)
        {
            if (!Enabled) { hover = false; down = false; }
            Invalidate();
            base.OnEnabledChanged(e);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;

            using (SolidBrush bg = new SolidBrush(BackColor)) g.FillRectangle(bg, ClientRectangle);

            Color t, b;
            if (!Enabled) { t = DisabledFillTop; b = DisabledFillBottom; }
            else if (hover || down) { t = HoverTop; b = HoverBottom; }
            else { t = FillTop; b = FillBottom; }

            float inset = Gfx.S(0.5f);
            RectangleF r = new RectangleF(inset, inset, Width - inset * 2f, Height - inset * 2f);
            using (GraphicsPath path = Gfx.RoundRect(r, Radius))
            {
                using (LinearGradientBrush br = new LinearGradientBrush(new RectangleF(0, 0, Math.Max(1, Width), Math.Max(1, Height)), t, b, 90f))
                    g.FillPath(br, path);

                float pw = Math.Max(1f, Gfx.S(1.2f));
                if (!Enabled)
                {
                    if (DisabledBorderColor.A > 0)
                    {
                        using (Pen p = new Pen(DisabledBorderColor, pw)) g.DrawPath(p, path);
                    }
                }
                else if ((hover || down) && HoverBorderColor.A > 0)
                {
                    using (Pen p = new Pen(HoverBorderColor, pw + Gfx.S(0.2f))) g.DrawPath(p, path);
                }
                else if (BorderColor.A > 0)
                {
                    using (Pen p = new Pen(BorderColor, pw)) g.DrawPath(p, path);
                }
            }

            Color tc = !Enabled ? DisabledTextColor : ((hover || down) ? HoverTextColor : TextColor);
            Gfx.DrawString(g, Text, Font, tc, new RectangleF(0f, down ? Gfx.S(0.7f) : 0f, Width, Height), StringAlignment.Center, StringAlignment.Center);
        }
    }

    internal class LinkButton : Control
    {
        private Color normalColor;
        private Color hoverColor;
        private bool hover;

        public LinkButton(Color parentBg, Color normal, Color hoverC)
        {
            BackColor = parentBg;
            normalColor = normal;
            hoverColor = hoverC;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            SetStyle(ControlStyles.Selectable, false);
            TabStop = false;
            Cursor = Cursors.Hand;
        }

        protected override void OnMouseEnter(EventArgs e) { hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { hover = false; Invalidate(); base.OnMouseLeave(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            using (SolidBrush bg = new SolidBrush(BackColor)) g.FillRectangle(bg, ClientRectangle);
            Gfx.DrawString(g, Text, Font, hover ? hoverColor : normalColor, ClientRectangle, StringAlignment.Center, StringAlignment.Center);
        }
    }

internal class DialControl : Control
    {
        // 螺旋刻度表盘：
        // 0 → 1 小时：15分（1点位）、30分（2点位）、1小时（3点位），给 15/30 分钟留足空间；
        // 之后每 30° = 1 小时：2、3、4……沿螺旋线一路排到 12 小时（12 点位置起，绕一圈多两格）。
        public const int MaxSecondsValue = 43200;   // 12 小时
        private const float ThetaMax = 420f;        // 12 小时对应的总角度（360° + 60°）
        private const float R0 = 42f;               // 起点半径（设计像素）
        private const float R1 = 90f;               // 终点半径（设计像素）
        private const float TrackThick = 6.5f;
        private const float TickOuter = 4.5f;
        private const float LabelOffset = 20f;

        private static readonly float[] MarkTheta = { 0f, 30f, 60f, 90f, 120f, 150f, 180f, 210f, 240f, 270f, 300f, 330f, 360f, 390f, 420f };
        private static readonly string[] MarkText = { "0", "15分", "30分", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12" };

        public int MaxSeconds = MaxSecondsValue;

        private int seconds;
        private bool dragging;
        private Font fBig, fNum;
        private Color cTrack = Color.FromArgb(233, 238, 245);
        private Color cBlue1 = Color.FromArgb(92, 180, 255);
        private Color cBlue2 = Color.FromArgb(47, 107, 245);

        public event EventHandler ValueChanged;

        public DialControl()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw | ControlStyles.Selectable, true);
            BackColor = Color.White;
            Cursor = Cursors.Hand;
            FontFamily fam = Gfx.PickFamily();
            fBig = new Font(fam, Gfx.S(21f), FontStyle.Bold, GraphicsUnit.Pixel);
            fNum = new Font(fam, Gfx.S(10f), FontStyle.Bold, GraphicsUnit.Pixel);
        }

        public int Seconds
        {
            get { return seconds; }
            set { SetSeconds(value, false); }
        }

        public bool Dragging { get { return dragging; } }

        private void SetSeconds(int v, bool fire)
        {
            if (v < 0) v = 0;
            if (v > MaxSeconds) v = MaxSeconds;
            if (seconds == v) return;
            seconds = v;
            Invalidate();
            if (fire)
            {
                EventHandler h = ValueChanged;
                if (h != null) h(this, EventArgs.Empty);
            }
        }

        public void AddSeconds(int delta)
        {
            SetSeconds(seconds + delta, true);
        }

        // ---------------- 螺旋几何 ----------------

        private static float Rho(float th)
        {
            if (th < 0f) th = 0f;
            if (th > ThetaMax) th = ThetaMax;
            return Gfx.S(R0 + (R1 - R0) * (th / ThetaMax));
        }

        // 时长 → 螺旋角
        private static float ThetaOfSeconds(double s)
        {
            if (s <= 0.0) return 0f;
            if (s >= MaxSecondsValue) return ThetaMax;
            double th;
            if (s <= 1800.0) th = s / 30.0;                              // 0~30 分：每 15 分钟 30°
            else if (s <= 3600.0) th = 60.0 + (s - 1800.0) / 60.0;       // 30 分~1 小时：30°
            else th = 90.0 + (s - 3600.0) / 120.0;                       // 1~12 小时：每小时 30°
            return (float)th;
        }

        // 螺旋角 → 时长
        private static double SecondsOfTheta(double th)
        {
            if (th <= 0.0) return 0.0;
            if (th >= ThetaMax) return MaxSecondsValue;
            if (th <= 60.0) return th * 30.0;
            if (th <= 90.0) return 1800.0 + (th - 60.0) * 60.0;
            return 3600.0 + (th - 90.0) * 120.0;
        }

        private static PointF PtAt(float th, float extra, float cx, float cy)
        {
            double rad = th * Math.PI / 180.0;
            float r = Rho(th) + extra;
            return new PointF(cx + (float)Math.Sin(rad) * r, cy - (float)Math.Cos(rad) * r);
        }

        // 找离鼠标最近的螺旋点
        private float NearestTheta(Point p, float cx, float cy, out float minDist)
        {
            float best = 0f, bd = float.MaxValue;
            for (int i = 0; i <= 420; i++)
            {
                PointF q = PtAt(i, 0f, cx, cy);
                float dx = p.X - q.X, dy = p.Y - q.Y;
                float d = dx * dx + dy * dy;
                if (d < bd) { bd = d; best = i; }
            }
            float lo = Math.Max(0f, best - 1f), hi = Math.Min(ThetaMax, best + 1f);
            for (float th = lo; th <= hi; th += 0.05f)
            {
                PointF q = PtAt(th, 0f, cx, cy);
                float dx = p.X - q.X, dy = p.Y - q.Y;
                float d = dx * dx + dy * dy;
                if (d < bd) { bd = d; best = th; }
            }
            minDist = (float)Math.Sqrt(bd);
            return best;
        }

        private void ApplyPoint(Point p, float cx, float cy)
        {
            float md;
            float th = NearestTheta(p, cx, cy, out md);
            int s = (int)Math.Round(SecondsOfTheta(th));
            if (s > MaxSeconds) s = MaxSeconds;
            SetSeconds(s, true);
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            base.OnMouseDown(e);
            if (e.Button != MouseButtons.Left) return;
            float cx = Width / 2f, cy = Height / 2f;
            float minDist;
            float th = NearestTheta(e.Location, cx, cy, out minDist);
            if (minDist > Gfx.S(21f)) return;
            dragging = true;
            Capture = true;
            try { Focus(); } catch { }
            int s = (int)Math.Round(SecondsOfTheta(th));
            if (s > MaxSeconds) s = MaxSeconds;
            SetSeconds(s, true);
            Invalidate();
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            base.OnMouseMove(e);
            if (!dragging) return;
            ApplyPoint(e.Location, Width / 2f, Height / 2f);
        }

        protected override void OnMouseUp(MouseEventArgs e)
        {
            base.OnMouseUp(e);
            if (dragging && e.Button == MouseButtons.Left)
            {
                dragging = false;
                Capture = false;
                Invalidate();
            }
        }

        protected override void OnMouseCaptureChanged(EventArgs e)
        {
            base.OnMouseCaptureChanged(e);
            if (!Capture && dragging)
            {
                dragging = false;
                Invalidate();
            }
        }

        protected override void OnMouseWheel(MouseEventArgs e)
        {
            base.OnMouseWheel(e);
            int dir = e.Delta > 0 ? 1 : -1;
            int step = ((ModifierKeys & Keys.Shift) == Keys.Shift) ? 60 : 1;
            AddSeconds(dir * step);
        }

        private PointF[] SpiralPoints(float from, float to, float cx, float cy)
        {
            float span = to - from;
            int n = Math.Max(2, (int)Math.Ceiling(span / 2.0f) + 1);
            PointF[] pts = new PointF[n];
            for (int i = 0; i < n; i++)
            {
                float th = from + span * i / (n - 1);
                pts[i] = PtAt(th, 0f, cx, cy);
            }
            return pts;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;

            using (SolidBrush bg = new SolidBrush(BackColor)) g.FillRectangle(bg, ClientRectangle);

            float cx = Width / 2f, cy = Height / 2f;
            float thNow = ThetaOfSeconds(seconds);
            float thick = Gfx.S(TrackThick);

            // 1) 螺旋轨道
            PointF[] pts = SpiralPoints(0f, ThetaMax, cx, cy);
            using (GraphicsPath path = new GraphicsPath())
            {
                path.AddLines(pts);
                using (Pen trackPen = new Pen(cTrack, thick))
                {
                    trackPen.StartCap = LineCap.Round;
                    trackPen.EndCap = LineCap.Round;
                    trackPen.LineJoin = LineJoin.Round;
                    g.DrawPath(trackPen, path);
                }
            }

            // 2) 已走过的螺旋段（蓝色进度）
            if (thNow > 0.3f)
            {
                PointF[] ppts = SpiralPoints(0f, thNow, cx, cy);
                using (GraphicsPath pp = new GraphicsPath())
                {
                    pp.AddLines(ppts);
                    using (LinearGradientBrush lb = new LinearGradientBrush(new RectangleF(0, 0, Math.Max(1, Width), Math.Max(1, Height)), cBlue1, cBlue2, 45f))
                    using (Pen arcPen = new Pen(lb, thick))
                    {
                        arcPen.StartCap = LineCap.Round;
                        arcPen.EndCap = LineCap.Round;
                        arcPen.LineJoin = LineJoin.Round;
                        g.DrawPath(arcPen, pp);
                    }
                }
            }

            // 3) 刻度：每 6° 一根细的，每 30° 一根粗的
            using (Pen minorPen = new Pen(Color.FromArgb(214, 221, 232), Math.Max(1f, Gfx.S(1.25f))))
            using (Pen majorPen = new Pen(Color.FromArgb(168, 180, 199), Math.Max(1f, Gfx.S(2.0f))))
            {
                minorPen.StartCap = LineCap.Round;
                minorPen.EndCap = LineCap.Round;
                majorPen.StartCap = LineCap.Round;
                majorPen.EndCap = LineCap.Round;
                for (int i = 0; i <= 70; i++)
                {
                    float th = i * 6f;
                    bool major = (i % 5 == 0);
                    PointF a = PtAt(th, Gfx.S(TickOuter), cx, cy);
                    PointF b = PtAt(th, Gfx.S(TickOuter + (major ? 9f : 5f)), cx, cy);
                    g.DrawLine(major ? majorPen : minorPen, a, b);
                }
            }

            // 4) 刻度文字（已经拖过的刻度变蓝，属于"渐进点亮"）
            float bw = Gfx.S(34f), bh = Gfx.S(15f);
            for (int i = 0; i < MarkTheta.Length; i++)
            {
                float th = MarkTheta[i];
                bool passed = seconds >= (int)Math.Round(SecondsOfTheta(th));
                Color tc = passed ? Color.FromArgb(47, 107, 245) : Color.FromArgb(118, 130, 150);
                PointF q = PtAt(th, Gfx.S(LabelOffset), cx, cy);
                Gfx.DrawString(g, MarkText[i], fNum, tc,
                    new RectangleF(q.X - bw / 2f, q.Y - bh / 2f, bw, bh), StringAlignment.Center, StringAlignment.Center);
            }

            // 5) 旋钮
            PointF kn = PtAt(thNow, 0f, cx, cy);
            float kx = kn.X, ky = kn.Y;
            float kr = Gfx.S(dragging ? 9.8f : 8.8f);
            if (dragging)
            {
                using (Pen glow = new Pen(Color.FromArgb(60, 47, 107, 245), Gfx.S(7f)))
                {
                    g.DrawEllipse(glow, kx - kr - Gfx.S(3f), ky - kr - Gfx.S(3f), (kr + Gfx.S(3f)) * 2f, (kr + Gfx.S(3f)) * 2f);
                }
            }
            using (SolidBrush sh = new SolidBrush(Color.FromArgb(30, 30, 60, 120)))
            {
                g.FillEllipse(sh, kx - kr, ky - kr + Gfx.S(2f), kr * 2f, kr * 2f);
            }
            using (SolidBrush wb = new SolidBrush(Color.White)) g.FillEllipse(wb, kx - kr, ky - kr, kr * 2f, kr * 2f);
            using (Pen kb = new Pen(cBlue2, Gfx.S(3f))) g.DrawEllipse(kb, kx - kr, ky - kr, kr * 2f, kr * 2f);

            // 6) 中心时长：时:分:秒
            int hh = seconds / 3600;
            int mm = (seconds % 3600) / 60;
            int ss = seconds % 60;
            string txt = string.Format("{0}:{1:00}:{2:00}", hh, mm, ss);
            Gfx.DrawString(g, txt, fBig, Color.FromArgb(27, 32, 43),
                new RectangleF(cx - Gfx.S(62f), cy - Gfx.S(17f), Gfx.S(124f), Gfx.S(34f)), StringAlignment.Center, StringAlignment.Center);
        }

        protected override void Dispose(bool disposing)
        {
            base.Dispose(disposing);
            if (disposing)
            {
                if (fBig != null) { try { fBig.Dispose(); } catch { } }
                if (fNum != null) { try { fNum.Dispose(); } catch { } }
            }
        }
    }

    internal class ShutdownScheduler
    {
        private DateTime target;

        public bool IsActive;

        public long RemainingSeconds
        {
            get
            {
                if (!IsActive) return 0;
                double s = (target - DateTime.Now).TotalSeconds;
                if (s <= 0) return 0;
                return (long)Math.Ceiling(s);
            }
        }

        public void MarkFinished() { IsActive = false; }

        private static bool RunShutdown(string args)
        {
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo("shutdown.exe", args);
                psi.CreateNoWindow = true;
                psi.UseShellExecute = false;
                psi.WindowStyle = ProcessWindowStyle.Hidden;
                using (Process p = Process.Start(psi))
                {
                    if (p == null) return false;
                    if (!p.WaitForExit(4000))
                    {
                        try { p.Kill(); } catch { }
                        return false;
                    }
                    return p.ExitCode == 0;
                }
            }
            catch { return false; }
        }

        public bool Start(long seconds)
        {
            if (seconds <= 0) return false;
            RunShutdown("/a");
            bool ok = RunShutdown("/s /f /t " + seconds.ToString());
            if (ok)
            {
                target = DateTime.Now.AddSeconds(seconds);
                IsActive = true;
            }
            return ok;
        }

        public void Cancel()
        {
            RunShutdown("/a");
            IsActive = false;
        }
    }

internal class PanelForm : Form
    {
        public const int PanelW = 460;
        public const int PanelH = 268;

        private static readonly Color C_BG = Color.White;
        private static readonly Color C_BORDER = Color.FromArgb(226, 229, 235);
        private static readonly Color C_TEXT = Color.FromArgb(27, 32, 43);
        private static readonly Color C_MUTED = Color.FromArgb(154, 163, 178);
        private static readonly Color C_ACCENT = Color.FromArgb(47, 123, 246);

        private Font fTitle, fStatus, fStart, fCancel, fSmall;
        private DialControl dial;
        private FlatButton btnStart, btnCancel;
        private LinkButton lnkExit;

        private bool active;
        private long remaining;
        private string errorText;

        public event Action<int> StartRequested;
        public event Action CancelRequested;
        public event Action HideRequested;
        public event Action ExitRequested;

        private static float S(float v) { return Gfx.S(v); }
        private static int Si(float v) { return Gfx.Si(v); }
        private static RectangleF RF(float x, float y, float w, float h) { return Gfx.RF(x, y, w, h); }
        private static Rectangle R(float x, float y, float w, float h) { return Gfx.R(x, y, w, h); }

        public PanelForm()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            AutoScaleMode = AutoScaleMode.None;
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual;
            ControlBox = false;
            MaximizeBox = false;
            MinimizeBox = false;
            TopMost = true;
            KeyPreview = true;
            ClientSize = new Size(Si(PanelW), Si(PanelH));
            BackColor = C_BG;
            Text = "定时关机";
            DoubleBuffered = true;

            FontFamily fam = Gfx.PickFamily();
            fTitle = new Font(fam, S(14.5f), FontStyle.Bold, GraphicsUnit.Pixel);
            fStatus = new Font(fam, S(12.5f), FontStyle.Regular, GraphicsUnit.Pixel);
            fStart = new Font(fam, S(17f), FontStyle.Bold, GraphicsUnit.Pixel);
            fCancel = new Font(fam, S(16f), FontStyle.Bold, GraphicsUnit.Pixel);
            fSmall = new Font(fam, S(11f), FontStyle.Regular, GraphicsUnit.Pixel);

            dial = new DialControl();
            dial.Bounds = R(6, 30, 232, 232);
            dial.ValueChanged += delegate
            {
                if (errorText != null)
                {
                    errorText = null;
                    InvalidateStatus();
                }
            };
            Controls.Add(dial);

            btnStart = new FlatButton(C_BG);
            btnStart.Bounds = R(256, 60, 186, 56);
            btnStart.Radius = Si(16f);
            btnStart.FillTop = Color.FromArgb(76, 154, 255);
            btnStart.FillBottom = Color.FromArgb(47, 111, 245);
            btnStart.HoverTop = Color.FromArgb(99, 170, 255);
            btnStart.HoverBottom = Color.FromArgb(64, 128, 250);
            btnStart.BorderColor = Color.Transparent;
            btnStart.HoverBorderColor = Color.FromArgb(90, 30, 84, 200);
            btnStart.TextColor = Color.White;
            btnStart.HoverTextColor = Color.White;
            btnStart.Font = fStart;
            btnStart.Text = "设定";
            btnStart.Click += delegate { AttemptStart(); };
            Controls.Add(btnStart);

            btnCancel = new FlatButton(C_BG);
            btnCancel.Bounds = R(256, 130, 186, 50);
            btnCancel.Radius = Si(14f);
            btnCancel.FillTop = Color.FromArgb(255, 122, 108);
            btnCancel.FillBottom = Color.FromArgb(234, 74, 68);
            btnCancel.HoverTop = Color.FromArgb(255, 143, 130);
            btnCancel.HoverBottom = Color.FromArgb(244, 92, 86);
            btnCancel.BorderColor = Color.Transparent;
            btnCancel.HoverBorderColor = Color.FromArgb(80, 200, 50, 50);
            btnCancel.TextColor = Color.White;
            btnCancel.HoverTextColor = Color.White;
            btnCancel.Font = fCancel;
            btnCancel.Text = "取消";
            btnCancel.Click += delegate
            {
                Action h = CancelRequested;
                if (h != null) h();
            };
            Controls.Add(btnCancel);

            lnkExit = new LinkButton(C_BG, Color.FromArgb(168, 176, 190), Color.FromArgb(47, 123, 246));
            lnkExit.Bounds = R(392, 238, 52, 20);
            lnkExit.Font = fSmall;
            lnkExit.Text = "退出";
            lnkExit.Click += delegate
            {
                Action h = ExitRequested;
                if (h != null) h();
            };
            Controls.Add(lnkExit);

            RefreshState(false, 0);
        }

        public bool IsDragging
        {
            get { return dial != null && dial.Dragging; }
        }

        public void SetDialSeconds(int sec)
        {
            if (dial != null) dial.Seconds = sec;
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= 0x80; // WS_EX_TOOLWINDOW
                return cp;
            }
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            ApplyShape();
        }

        protected override void OnResize(EventArgs e)
        {
            base.OnResize(e);
            if (IsHandleCreated) ApplyShape();
        }

        private void ApplyShape()
        {
            using (GraphicsPath p = Gfx.RoundRect(new RectangleF(0, 0, Width, Height), S(18f)))
            {
                Region = new Region(p);
            }
        }

        private void InvalidateStatus()
        {
            if (IsHandleCreated) Invalidate(R(246, 186, 210, 34));
        }

        private void AttemptStart()
        {
            int total = dial.Seconds;
            if (total <= 0)
            {
                errorText = "请先在左侧表盘上拖动选择时长";
                InvalidateStatus();
                return;
            }
            errorText = null;
            Action<int> h = StartRequested;
            if (h != null) h(total);
            InvalidateStatus();
        }

        public void RefreshState(bool isActive, long remain)
        {
            if (active == isActive && remaining == remain) return;
            active = isActive;
            remaining = remain;
            InvalidateStatus();
        }

        public void SetError(string msg)
        {
            errorText = msg;
            InvalidateStatus();
        }

        public void ClearError()
        {
            if (errorText != null)
            {
                errorText = null;
                InvalidateStatus();
            }
        }

        protected override void OnMouseWheel(MouseEventArgs e)
        {
            base.OnMouseWheel(e);
            if (dial != null)
            {
                int dir = e.Delta > 0 ? 1 : -1;
                int step = ((ModifierKeys & Keys.Shift) == Keys.Shift) ? 60 : 1;
                dial.AddSeconds(dir * step);
            }
        }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            base.OnKeyDown(e);
            if (e.KeyCode == Keys.Escape)
            {
                e.Handled = true;
                Action h = HideRequested;
                if (h != null) h();
            }
            else if (e.KeyCode == Keys.Enter && !e.Shift && !e.Control && !e.Alt)
            {
                e.Handled = true;
                e.SuppressKeyPress = true;
                AttemptStart();
            }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;

            using (SolidBrush br = new SolidBrush(C_BG)) g.FillRectangle(br, ClientRectangle);

            using (GraphicsPath path = Gfx.RoundRect(RF(0.5f, 0.5f, PanelW - 1f, PanelH - 1f), S(18f)))
            using (Pen pen = new Pen(C_BORDER, Math.Max(1f, S(1.2f))))
            {
                g.DrawPath(pen, path);
            }

            // 标题
            PowerGlyph.Draw(g, RF(22f, 15f, 18f, 18f), C_ACCENT);
            Gfx.DrawString(g, "定时关机", fTitle, C_TEXT, RF(46f, 12f, 120f, 24f), StringAlignment.Near, StringAlignment.Center);

            // 分隔线
            using (Pen dv = new Pen(Color.FromArgb(240, 242, 246), Math.Max(1f, S(1f))))
            {
                g.DrawLine(dv, S(248f), S(42f), S(248f), S(226f));
            }

            // 右侧状态
            string status;
            Color sc;
            if (errorText != null) { status = errorText; sc = Color.FromArgb(222, 62, 70); }
            else if (active) { status = "剩余 " + Gfx.FormatHMS(remaining); sc = C_ACCENT; }
            else { status = "拖动螺旋刻度选时长 · 滚轮调秒"; sc = C_MUTED; }
            Gfx.DrawString(g, status, fStatus, sc, RF(244f, 192f, 202f, 22f), StringAlignment.Center, StringAlignment.Center);

            base.OnPaint(e);
        }

        protected override void Dispose(bool disposing)
        {
            base.Dispose(disposing);
            if (disposing)
            {
                Font[] fonts = new Font[] { fTitle, fStatus, fStart, fCancel, fSmall };
                for (int i = 0; i < fonts.Length; i++)
                {
                    if (fonts[i] != null) { try { fonts[i].Dispose(); } catch { } }
                }
            }
        }
    }

    internal class HiddenHost : Form
    {
        public event EventHandler TaskbarRestarted;

        public HiddenHost()
        {
            ShowInTaskbar = false;
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            Location = new Point(-30000, -30000);
            Size = new Size(1, 1);
        }

        protected override void SetVisibleCore(bool value)
        {
            if (!IsHandleCreated) CreateHandle();
            base.SetVisibleCore(false);
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == TrayContext.WM_TASKBARCREATED)
            {
                EventHandler h = TaskbarRestarted;
                if (h != null) h(this, EventArgs.Empty);
            }
            base.WndProc(ref m);
        }
    }

    internal class TrayContext : ApplicationContext
    {
        public static readonly int WM_TASKBARCREATED = Native.RegisterWindowMessage("TaskbarCreated");

        private readonly NotifyIcon tray;
        private readonly HiddenHost host;
        private readonly PanelForm panel;
        private readonly ShutdownScheduler sched = new ShutdownScheduler();
        private readonly Icon icon;
        private readonly System.Windows.Forms.Timer stateTimer;
        private readonly System.Windows.Forms.Timer hoverTimer;

        private bool lastActive;
        private long lastRemain = -1;
        private int hoverMiss;
        private bool previewMode;
        private bool exiting;
        private System.Windows.Forms.Timer previewTimer;
        private FieldInfo trayWindowField;
        private FieldInfo trayIdField;

        public TrayContext()
        {
            icon = TrayIconFactory.Create();

            tray = new NotifyIcon();
            tray.Icon = icon;
            tray.Text = "定时关机 · 未设置";
            tray.Visible = true;
            tray.MouseMove += OnTrayMouseMove;
            tray.MouseClick += OnTrayMouseClick;

            host = new HiddenHost();
            IntPtr dummy = host.Handle; // 强制创建消息窗口
            host.TaskbarRestarted += delegate
            {
                try
                {
                    tray.Visible = false;
                    tray.Visible = true;
                }
                catch { }
            };

            panel = new PanelForm();
            panel.StartRequested += delegate(int sec) { StartShutdown(sec); };
            panel.CancelRequested += delegate { CancelShutdown(); };
            panel.HideRequested += delegate { HidePanel(); };
            panel.ExitRequested += delegate { ExitApp(); };

            stateTimer = new System.Windows.Forms.Timer();
            stateTimer.Interval = 200;
            stateTimer.Tick += delegate { UpdateState(false); };

            hoverTimer = new System.Windows.Forms.Timer();
            hoverTimer.Interval = 200;
            hoverTimer.Tick += delegate { HoverTick(); };

            UpdateState(true);
        }

        public void ShowPreview(int presetSeconds)
        {
            previewMode = true;
            if (previewTimer != null) { try { previewTimer.Stop(); previewTimer.Dispose(); } catch { } }
            previewTimer = new System.Windows.Forms.Timer();
            previewTimer.Interval = 400;
            previewTimer.Tick += delegate
            {
                previewTimer.Stop();
                if (presetSeconds > 0) panel.SetDialSeconds(presetSeconds);
                ShowPanel();
            };
            previewTimer.Start();
        }

        private void StartShutdown(int seconds)
        {
            if (sched.Start(seconds))
            {
                panel.ClearError();
                UpdateState(true);
            }
            else
            {
                panel.SetError("设置失败：无法调用系统关机命令");
            }
        }

        private void CancelShutdown()
        {
            sched.Cancel();
            panel.ClearError();
            UpdateState(true);
        }

        private void UpdateState(bool force)
        {
            bool act = sched.IsActive;
            long remain = act ? sched.RemainingSeconds : 0;
            if (act && remain <= 0)
            {
                act = false;
                sched.MarkFinished();
            }
            if (!force && act == lastActive && remain == lastRemain) return;
            lastActive = act;
            lastRemain = remain;

            try
            {
                tray.Text = act ? ("定时关机 · 剩余 " + Gfx.FormatHMS(remain)) : "定时关机 · 未设置";
            }
            catch { }

            panel.RefreshState(act, remain);

            if (act)
            {
                if (!stateTimer.Enabled) stateTimer.Start();
            }
            else
            {
                if (stateTimer.Enabled) stateTimer.Stop();
            }
        }

        private void OnTrayMouseMove(object sender, MouseEventArgs e)
        {
            if (!panel.Visible) ShowPanel();
        }

        private void OnTrayMouseClick(object sender, MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left)
            {
                if (!panel.Visible) ShowPanel();
                else panel.Activate();
            }
        }

        private void ShowPanel()
        {
            if (panel.Visible) return;
            PositionPanel();
            bool act = sched.IsActive && sched.RemainingSeconds > 0;
            panel.RefreshState(act, act ? sched.RemainingSeconds : 0);
            panel.Show();
            panel.Activate();
            hoverMiss = 0;
            hoverTimer.Start();
        }

        private void HidePanel()
        {
            hoverTimer.Stop();
            hoverMiss = 0;
            if (panel.Visible) panel.Hide();
        }

        private void HoverTick()
        {
            if (previewMode) return;
            if (!panel.Visible)
            {
                hoverTimer.Stop();
                return;
            }
            if (panel.IsDragging)
            {
                hoverMiss = 0;
                return;
            }
            Point cur = Cursor.Position;
            if (panel.Bounds.Contains(cur))
            {
                hoverMiss = 0;
                return;
            }
            if (GetTrayIconRect().Contains(cur))
            {
                hoverMiss = 0;
                return;
            }
            Rectangle pb = panel.Bounds;
            int pad = Gfx.Si(20f);
            pb.Inflate(pad, pad);
            if (pb.Contains(cur))
            {
                hoverMiss = 0;
                return;
            }
            hoverMiss++;
            if (hoverMiss >= 2) HidePanel();
        }

        private void PositionPanel()
        {
            Rectangle ir = GetTrayIconRect();
            Screen scr = Screen.FromRectangle(ir);
            Rectangle sb = scr.Bounds;
            int margin = Gfx.Si(8f);
            int x = ir.Right - panel.Width + Gfx.Si(10f);
            int y = ir.Top - panel.Height - margin;
            if (y < sb.Top + margin) y = ir.Bottom + margin;
            if (y + panel.Height > sb.Bottom - margin) y = sb.Bottom - margin - panel.Height;
            if (x < sb.Left + margin) x = sb.Left + margin;
            if (x + panel.Width > sb.Right - margin) x = sb.Right - margin - panel.Width;
            panel.Location = new Point(x, y);
        }

        private Rectangle GetTrayIconRect()
        {
            try
            {
                if (trayWindowField == null)
                {
                    trayWindowField = typeof(NotifyIcon).GetField("window", BindingFlags.Instance | BindingFlags.NonPublic);
                    trayIdField = typeof(NotifyIcon).GetField("id", BindingFlags.Instance | BindingFlags.NonPublic);
                }
                if (trayWindowField != null && trayIdField != null)
                {
                    NativeWindow nw = trayWindowField.GetValue(tray) as NativeWindow;
                    object idObj = trayIdField.GetValue(tray);
                    if (nw != null && idObj != null)
                    {
                        Native.NOTIFYICONIDENTIFIER nid = new Native.NOTIFYICONIDENTIFIER();
                        nid.cbSize = Marshal.SizeOf(typeof(Native.NOTIFYICONIDENTIFIER));
                        nid.hWnd = nw.Handle;
                        nid.uID = Convert.ToUInt32(idObj);
                        Native.RECT rc;
                        int hr = Native.Shell_NotifyIconGetRect(ref nid, out rc);
                        if (hr == 0)
                        {
                            Rectangle r = Rectangle.FromLTRB(rc.Left, rc.Top, rc.Right, rc.Bottom);
                            if (r.Width > 0 && r.Height > 0) return r;
                        }
                    }
                }
            }
            catch { }
            Rectangle sb = Screen.PrimaryScreen.Bounds;
            return new Rectangle(sb.Right - 150, sb.Bottom - 48, 48, 48);
        }

        private void ExitApp()
        {
            if (exiting) return;
            exiting = true;
            try { tray.Visible = false; } catch { }
            Application.Exit();
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                exiting = true;
                try { if (previewTimer != null) { previewTimer.Stop(); previewTimer.Dispose(); } } catch { }
                try { hoverTimer.Dispose(); } catch { }
                try { stateTimer.Dispose(); } catch { }
                try { if (tray != null) { tray.Visible = false; tray.Dispose(); } } catch { }
                try { if (panel != null) panel.Dispose(); } catch { }
                try { if (host != null) host.Dispose(); } catch { }
                try { if (icon != null) icon.Dispose(); } catch { }
            }
            base.Dispose(disposing);
        }
    }

    internal static class Program
    {
        [STAThread]
        private static void Main(string[] args)
        {
            bool createdNew = false;
            Mutex mutex = null;
            try
            {
                mutex = new Mutex(true, "Local\\DoubaoShutdownTray_SingleInstance", out createdNew);
            }
            catch { createdNew = true; }
            if (!createdNew) return;

            try { Native.SetProcessDPIAware(); } catch { }
            try
            {
                using (Graphics g = Graphics.FromHwnd(IntPtr.Zero))
                {
                    float sc = g.DpiX / 96f;
                    if (sc < 1f) sc = 1f;
                    if (sc > 3f) sc = 3f;
                    Gfx.DpiScale = sc;
                }
            }
            catch { Gfx.DpiScale = 1f; }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            bool preview = false;
            int previewSeconds = 0;
            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "--preview", StringComparison.OrdinalIgnoreCase))
                {
                    preview = true;
                    if (i + 1 < args.Length)
                    {
                        int.TryParse(args[i + 1], out previewSeconds);
                    }
                }
            }

            TrayContext ctx = new TrayContext();
            try
            {
                if (preview) ctx.ShowPreview(previewSeconds);
                Application.Run(ctx);
            }
            finally
            {
                ctx.Dispose();
                if (mutex != null)
                {
                    try { mutex.ReleaseMutex(); } catch { }
                    mutex.Dispose();
                }
            }
        }
    }
}
