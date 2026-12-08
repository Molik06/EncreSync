// EncreSync-Setup : télécharge la dernière version d'EncreSync depuis les « Releases » GitHub (dépôt public),
// vérifie son empreinte SHA-256 et son auto-test, puis l'installe pour l'utilisateur courant
// (%LOCALAPPDATA%\Programs\EncreSync), sans droits administrateur et sans aucun identifiant.
//
// Compilé par le compilateur C# livré avec Windows (.NET Framework 4.x, présent sur tout Windows 10/11) :
// rien à installer, exe de quelques dizaines de Ko. Syntaxe C# 5 volontairement (limite de ce compilateur).
//
// L'installation proprement dite (copie atomique, raccourcis, entrée « Applications installées ») est faite
// par la nouvelle version d'EncreSync elle-même (EncreSync.exe --install) : une seule logique, testée.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.IO.Compression;
using System.IO.Pipes;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace EncreSyncSetup
{
    class SetupException : Exception
    {
        public readonly string Kind;
        public SetupException(string message, string kind) : base(message) { Kind = kind; }
    }

    class ReleaseInfo
    {
        public string Version, Tag, ZipName, ZipUrl, ShaUrl;
        public long ZipSize;
    }

    class Options
    {
        public bool Silent, NoLaunch, SelfTest, Desktop = true, Autostart = true;
        public string FromZip, Sha256, Target, Tag, ResultFile, Screenshot;
        public float UiScale = 1f;

        public static Options Parse(string[] a)
        {
            Options o = new Options();
            bool desktopSet = false, autostartSet = false;
            for (int i = 0; i < a.Length; i++)
            {
                switch (a[i].ToLowerInvariant())
                {
                    case "--silent": o.Silent = true; break;
                    case "--no-launch": o.NoLaunch = true; break;
                    case "--selftest": o.SelfTest = true; break;
                    case "--desktop": o.Desktop = true; desktopSet = true; break;
                    case "--no-desktop": o.Desktop = false; desktopSet = true; break;
                    case "--autostart": o.Autostart = true; autostartSet = true; break;
                    case "--no-autostart": o.Autostart = false; autostartSet = true; break;
                    case "--from-zip": o.FromZip = Next(a, ref i); break;
                    case "--sha256": o.Sha256 = Next(a, ref i); break;
                    case "--target": o.Target = Next(a, ref i); break;
                    case "--tag": o.Tag = Next(a, ref i); break;
                    case "--result-file": o.ResultFile = Next(a, ref i); break;
                    // Contrôle de mise en page (CI) : capture de la fenêtre, avec un zoom simulé (1.5 = écran à 150 %).
                    case "--screenshot": o.Screenshot = Next(a, ref i); break;
                    case "--ui-scale":
                        float z;
                        if (float.TryParse(Next(a, ref i), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out z) && z >= 0.5f && z <= 4f) o.UiScale = z;
                        break;
                }
            }
            if (o.Silent && !desktopSet) o.Desktop = false;
            if (o.Silent && !autostartSet) o.Autostart = false;
            return o;
        }

        static string Next(string[] a, ref int i) { return i + 1 < a.Length ? a[++i] : ""; }
    }

    static class Log
    {
        static readonly object Gate = new object();
        static string path;

        public static void Init()
        {
            try
            {
                string dir = Path.Combine(Paths.LocalAppData, "EncreSync");
                Directory.CreateDirectory(dir);
                path = Path.Combine(dir, "setup.log");
                if (File.Exists(path) && new FileInfo(path).Length > 1000000) File.Delete(path);
            }
            catch (Exception) { path = null; }
        }

        public static void Write(string line)
        {
            if (path == null) return;
            lock (Gate)
            {
                try { File.AppendAllText(path, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + line + Environment.NewLine, Encoding.UTF8); }
                catch (Exception) { }
            }
        }
    }

    static class Paths
    {
        public static string LocalAppData { get { return Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData); } }
        public static string AppData { get { return Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData); } }
        public static string DefaultTarget { get { return Path.Combine(LocalAppData, "Programs", "EncreSync"); } }

        public static string Updates
        {
            get
            {
                string d = Path.Combine(LocalAppData, "EncreSync", "updates");
                Directory.CreateDirectory(d);
                return d;
            }
        }
    }

    class GitHubClient
    {
        const string Api = "https://api.github.com";
        readonly string repo;

        public GitHubClient(string repo)
        {
            if (repo == null || !Regex.IsMatch(repo, @"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$"))
                throw new SetupException("Installateur compilé sans dépôt GitHub valide.", "config");
            this.repo = repo;
        }

        HttpWebRequest Make(string url, string accept)
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
            req.UserAgent = "EncreSync-Setup/" + BuildInfo.Version;
            req.Accept = accept;
            req.AllowAutoRedirect = false;
            req.Timeout = 30000;
            req.ReadWriteTimeout = 120000;
            req.Headers["X-GitHub-Api-Version"] = "2022-11-28";
            return req;
        }

        static HttpWebResponse Send(HttpWebRequest req)
        {
            try { return (HttpWebResponse)req.GetResponse(); }
            catch (WebException e)
            {
                HttpWebResponse r = e.Response as HttpWebResponse;
                if (r != null) return r;
                throw new SetupException("GitHub est injoignable : vérifie la connexion Internet (" + e.Status + ").", "offline");
            }
        }

        void Check(HttpWebResponse r, string what)
        {
            int c = (int)r.StatusCode;
            if (c < 400) return;
            string remaining = r.Headers["X-RateLimit-Remaining"];
            r.Close();
            if ((c == 403 || c == 429) && remaining == "0") throw new SetupException("Trop de demandes envoyées à GitHub : réessaie dans une heure.", "rate");
            if (c == 401 || c == 403 || c == 404)
                throw new SetupException(what + " introuvable sur GitHub (dépôt " + repo + " renommé ou privé ?).", "access");
            throw new SetupException("GitHub a répondu " + c + " (" + what + ").", "error");
        }

        static string ReadText(HttpWebResponse r)
        {
            using (StreamReader sr = new StreamReader(r.GetResponseStream(), Encoding.UTF8)) return sr.ReadToEnd();
        }

        public void CheckAccess()
        {
            using (HttpWebResponse r = Send(Make(Api + "/repos/" + repo, "application/vnd.github+json"))) Check(r, "Dépôt");
        }

        public ReleaseInfo Latest(string tag)
        {
            string url = Api + "/repos/" + repo + (string.IsNullOrEmpty(tag) ? "/releases/latest" : "/releases/tags/" + tag);
            using (HttpWebResponse r = Send(Make(url, "application/vnd.github+json")))
            {
                if ((int)r.StatusCode == 404)
                {
                    r.Close();
                    CheckAccess();
                    throw new SetupException("Aucune version n'est encore publiée sur GitHub.", "none");
                }
                Check(r, "Version");
                return Parse(ReadText(r));
            }
        }

        static ReleaseInfo Parse(string json)
        {
            Dictionary<string, object> d = new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string, object>;
            if (d == null) throw new SetupException("Réponse de GitHub illisible.", "error");
            ReleaseInfo rel = new ReleaseInfo();
            rel.Tag = d.ContainsKey("tag_name") ? Convert.ToString(d["tag_name"]) : "";
            Match m = Regex.Match(rel.Tag, @"^v?(\d+\.\d+\.\d+)$");
            if (!m.Success) throw new SetupException("Numéro de version inattendu sur GitHub : " + rel.Tag, "incomplete");
            rel.Version = m.Groups[1].Value;
            rel.ZipName = "EncreSync-" + rel.Version + "-win64.zip";
            object[] assets = d.ContainsKey("assets") ? d["assets"] as object[] : null;
            if (assets != null)
            {
                foreach (object o in assets)
                {
                    Dictionary<string, object> a = o as Dictionary<string, object>;
                    if (a == null || !a.ContainsKey("name")) continue;
                    string name = Convert.ToString(a["name"]);
                    if (name == rel.ZipName)
                    {
                        rel.ZipUrl = Convert.ToString(a["url"]);
                        rel.ZipSize = Convert.ToInt64(a["size"]);
                    }
                    else if (name == rel.ZipName + ".sha256") rel.ShaUrl = Convert.ToString(a["url"]);
                }
            }
            if (string.IsNullOrEmpty(rel.ZipUrl) || string.IsNullOrEmpty(rel.ShaUrl))
                throw new SetupException("La version " + rel.Version + " est incomplète sur GitHub (archive ou empreinte absente).", "incomplete");
            return rel;
        }

        HttpWebResponse OpenAsset(string apiUrl)
        {
            HttpWebResponse r = Send(Make(apiUrl, "application/octet-stream"));
            int c = (int)r.StatusCode;
            if (c == 301 || c == 302 || c == 303 || c == 307 || c == 308)
            {
                string loc = r.Headers["Location"];
                r.Close();
                if (string.IsNullOrEmpty(loc) || !loc.StartsWith("https://"))
                    throw new SetupException("Redirection de téléchargement inattendue : refusée.", "integrity");
                r = Send(Make(loc, "*/*"));      // lien signé et temporaire vers le stockage de GitHub
            }
            Check(r, "Fichier");
            return r;
        }

        public string FetchSha(ReleaseInfo rel)
        {
            string text;
            using (HttpWebResponse r = OpenAsset(rel.ShaUrl)) text = ReadText(r);
            string sha = text.Trim().Split(new char[] { ' ', '\t', '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)[0].ToLowerInvariant();
            if (!Regex.IsMatch(sha, "^[0-9a-f]{64}$")) throw new SetupException("Empreinte SHA-256 publiée illisible : installation refusée.", "integrity");
            return sha;
        }

        public void Download(ReleaseInfo rel, string dest, string expectedSha, Action<long, long> progress, Func<bool> cancel)
        {
            if (rel.ZipSize <= 0 || rel.ZipSize > 700L * 1024 * 1024) throw new SetupException("Taille d'archive inattendue : installation refusée.", "integrity");
            string part = dest + ".part";
            try
            {
                using (HttpWebResponse r = OpenAsset(rel.ZipUrl))
                using (Stream s = r.GetResponseStream())
                using (FileStream f = new FileStream(part, FileMode.Create, FileAccess.Write))
                using (SHA256 sha = SHA256.Create())
                {
                    byte[] buf = new byte[1 << 16];
                    long done = 0;
                    int n;
                    while ((n = s.Read(buf, 0, buf.Length)) > 0)
                    {
                        if (cancel()) throw new SetupException("Téléchargement annulé.", "cancel");
                        done += n;
                        if (done > rel.ZipSize) throw new SetupException("Archive plus grosse qu'annoncé : refusée.", "integrity");
                        sha.TransformBlock(buf, 0, n, null, 0);
                        f.Write(buf, 0, n);
                        progress(done, rel.ZipSize);
                    }
                    sha.TransformFinalBlock(new byte[0], 0, 0);
                    if (done != rel.ZipSize) throw new SetupException("Téléchargement incomplet : réessaie.", "offline");
                    if (Installer.Hex(sha.Hash) != expectedSha)
                        throw new SetupException("L'empreinte SHA-256 ne correspond pas à celle publiée : fichier refusé.", "integrity");
                }
                if (File.Exists(dest)) File.Delete(dest);
                File.Move(part, dest);
            }
            catch (WebException e) { throw new SetupException("Téléchargement interrompu : " + e.Message, "offline"); }
            catch (IOException e) { throw new SetupException("Téléchargement interrompu : " + e.Message, "offline"); }
            finally
            {
                try { if (File.Exists(part)) File.Delete(part); } catch (Exception) { }
            }
        }
    }

    static class Installer
    {
        public static string Hex(byte[] b) { return BitConverter.ToString(b).Replace("-", "").ToLowerInvariant(); }

        /// Petit fichier JSON écrit par EncreSync (marqueur d'installation, résultat) ; null s'il est absent ou illisible.
        static Dictionary<string, object> ReadJson(string path)
        {
            try { return new JavaScriptSerializer().DeserializeObject(File.ReadAllText(path, Encoding.UTF8)) as Dictionary<string, object>; }
            catch (Exception) { return null; }
        }

        public static string FileSha(string p)
        {
            using (SHA256 sha = SHA256.Create())
            using (FileStream fs = File.OpenRead(p)) return Hex(sha.ComputeHash(fs));
        }

        public static string VersionFromZipName(string name)
        {
            Match m = Regex.Match(name ?? "", @"^EncreSync-(\d+\.\d+\.\d+)-win64\.zip$", RegexOptions.IgnoreCase);
            return m.Success ? m.Groups[1].Value : null;
        }

        public static string InstalledVersion(string target)
        {
            Dictionary<string, object> d = ReadJson(Path.Combine(target, "encresync-install.json"));
            if (d != null && d.ContainsKey("version")) return Convert.ToString(d["version"]);
            return File.Exists(Path.Combine(target, "EncreSync.exe")) ? "?" : null;
        }

        public static void SafeExtract(string zipPath, string dest)
        {
            if (Directory.Exists(dest)) Directory.Delete(dest, true);
            Directory.CreateDirectory(dest);
            string root = Path.GetFullPath(dest).TrimEnd('\\') + "\\";
            try
            {
                using (ZipArchive z = ZipFile.OpenRead(zipPath))
                {
                    if (z.Entries.Count > 20000) throw new SetupException("Archive refusée (trop de fichiers).", "integrity");
                    long total = 0;
                    foreach (ZipArchiveEntry e in z.Entries)
                    {
                        total += e.Length;
                        if (total > 2L * 1024 * 1024 * 1024) throw new SetupException("Archive refusée (trop volumineuse).", "integrity");
                        string name = e.FullName.Replace('/', '\\');
                        if (name.Length == 0) continue;
                        string full;
                        try { full = Path.GetFullPath(Path.Combine(dest, name)); }
                        catch (Exception) { throw new SetupException("Archive refusée (chemin invalide : " + e.FullName + ").", "integrity"); }
                        if (!full.StartsWith(root, StringComparison.OrdinalIgnoreCase))
                            throw new SetupException("Archive refusée (chemin interdit : " + e.FullName + ").", "integrity");
                        if (name.EndsWith("\\")) { Directory.CreateDirectory(full); continue; }
                        Directory.CreateDirectory(Path.GetDirectoryName(full));
                        e.ExtractToFile(full, true);
                    }
                }
            }
            catch (SetupException) { TryDelete(dest); throw; }
            catch (InvalidDataException e) { TryDelete(dest); throw new SetupException("Archive illisible : " + e.Message, "integrity"); }
            catch (IOException e) { TryDelete(dest); throw new SetupException("Extraction impossible : " + e.Message, "disk"); }
        }

        static void TryDelete(string dir)
        {
            try { if (Directory.Exists(dir)) Directory.Delete(dir, true); } catch (Exception) { }
        }

        static string Quote(string s) { return "\"" + s.TrimEnd('\\') + "\""; }

        static int RunAndWait(string exe, string args, string cwd, Dictionary<string, string> env, int timeoutSec)
        {
            ProcessStartInfo psi = new ProcessStartInfo(exe, args);
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.WorkingDirectory = cwd;
            if (env != null) foreach (KeyValuePair<string, string> kv in env) psi.EnvironmentVariables[kv.Key] = kv.Value;
            using (Process p = Process.Start(psi))
            {
                if (!p.WaitForExit(timeoutSec * 1000))
                {
                    try { p.Kill(); } catch (Exception) { }
                    throw new SetupException("Délai dépassé (" + Path.GetFileName(exe) + " " + args.Split(' ')[0] + ").", "timeout");
                }
                return p.ExitCode;
            }
        }

        static string PipeName()
        {
            return "EncreSync-" + (Environment.GetEnvironmentVariable("USERNAME") ?? Environment.UserName);
        }

        /// Demande à l'EncreSync ouvert de se fermer proprement (il termine d'abord une synchro en cours).
        /// Les versions d'avant la 1.3 ne connaissent pas cette demande : on invite alors à le fermer à la main.
        public static bool CloseRunning(int timeoutSec, Action<string> say)
        {
            Process[] procs = Process.GetProcessesByName("EncreSync");
            if (procs.Length == 0) return true;
            Log.Write("EncreSync ouvert (" + procs.Length + " processus) : demande de fermeture");
            try
            {
                using (NamedPipeClientStream pipe = new NamedPipeClientStream(".", PipeName(), PipeDirection.Out))
                {
                    pipe.Connect(3000);
                    byte[] b = Encoding.ASCII.GetBytes("quit");
                    pipe.Write(b, 0, b.Length);
                    pipe.Flush();
                }
            }
            catch (Exception e) { Log.Write("Canal de fermeture indisponible : " + e.Message); }
            DateTime start = DateTime.Now;
            bool asked = false;
            while ((DateTime.Now - start).TotalSeconds < timeoutSec)
            {
                bool alive = false;
                foreach (Process p in procs)
                {
                    try { if (!p.HasExited) alive = true; } catch (Exception) { }
                }
                if (!alive) return true;
                if (!asked && (DateTime.Now - start).TotalSeconds > 15)
                {
                    asked = true;
                    say("EncreSync est encore ouvert : quitte-le (clic droit sur son icône près de l'horloge › Quitter). L'installation reprendra toute seule.");
                }
                Thread.Sleep(500);
            }
            return false;
        }

        public static string Run(Options o, ReleaseInfo rel, Action<int, string> report, Func<bool> cancel)
        {
            string target = string.IsNullOrEmpty(o.Target) ? Paths.DefaultTarget : Path.GetFullPath(o.Target).TrimEnd('\\');
            string zip, version;
            bool downloaded = false;
            if (!string.IsNullOrEmpty(o.FromZip))
            {
                zip = Path.GetFullPath(o.FromZip);
                version = VersionFromZipName(Path.GetFileName(zip));
                if (version == null) throw new SetupException("Nom d'archive inattendu : " + Path.GetFileName(zip), "config");
                if (string.IsNullOrEmpty(o.Sha256)) throw new SetupException("--sha256 est obligatoire avec --from-zip.", "config");
                report(5, "Vérification de l'archive…");
                if (FileSha(zip) != o.Sha256.Trim().ToLowerInvariant()) throw new SetupException("Empreinte SHA-256 différente : archive refusée.", "integrity");
            }
            else
            {
                GitHubClient gh = new GitHubClient(BuildInfo.Repo);
                if (rel == null)
                {
                    report(2, "Recherche de la dernière version…");
                    rel = gh.Latest(o.Tag);
                }
                version = rel.Version;
                report(4, "Lecture de l'empreinte publiée…");
                string sha = gh.FetchSha(rel);
                zip = Path.Combine(Paths.Updates, rel.ZipName);
                gh.Download(rel, zip, sha, delegate (long done, long total)
                {
                    report(5 + (int)(75 * done / Math.Max(1, total)),
                           string.Format("Téléchargement d'EncreSync {0} : {1:0.0} / {2:0.0} Mo", rel.Version, done / 1e6, total / 1e6));
                }, cancel);
                downloaded = true;
            }
            if (cancel()) throw new SetupException("Installation annulée.", "cancel");

            report(82, "Extraction…");
            string stage = Path.Combine(Paths.Updates, "setup-" + version);
            SafeExtract(zip, stage);
            string app = Path.Combine(stage, "EncreSync");
            string exe = Path.Combine(app, "EncreSync.exe");
            if (!File.Exists(exe)) throw new SetupException("Archive incomplète : EncreSync.exe absent.", "integrity");
            if (downloaded) { try { File.Delete(zip); } catch (Exception) { } }

            report(88, "Vérification de la nouvelle version (auto-test)…");
            if (RunAndWait(exe, "--selftest", app, null, 300) != 0)
                throw new SetupException("La version téléchargée a échoué à son auto-test : rien n'a été installé.", "selftest");
            if (cancel()) throw new SetupException("Installation annulée.", "cancel");

            report(93, "Fermeture d'EncreSync s'il est ouvert…");
            if (!CloseRunning(600, delegate (string msg) { report(93, msg); }))
                throw new SetupException("EncreSync est encore ouvert. Quitte-le (clic droit sur son icône près de l'horloge › Quitter), puis clique « Réessayer ».", "locked");

            report(95, "Installation…");
            string resultFile = Path.Combine(Path.GetTempPath(), "encresync-setup-" + Guid.NewGuid().ToString("N") + ".json");
            string args = "--install --target " + Quote(target) + " --result-file " + Quote(resultFile) +
                          (o.Desktop ? " --desktop" : "") + (o.Autostart ? " --autostart" : "") + (o.NoLaunch ? " --no-launch" : "");
            int code = RunAndWait(exe, args, app, null, 900);
            Dictionary<string, object> res = ReadJson(resultFile);
            try { File.Delete(resultFile); } catch (Exception) { }
            bool ok = res != null && res.ContainsKey("ok") && true.Equals(res["ok"]);
            if (code != 0 || !ok)
            {
                string err = res != null && res.ContainsKey("error") ? Convert.ToString(res["error"]) : "code " + code;
                throw new SetupException("L'installation a échoué : " + err, res != null && res.ContainsKey("kind") ? Convert.ToString(res["kind"]) : "install");
            }
            report(100, "Terminé.");
            Log.Write("Installé : " + version + " dans " + target);
            return version;
        }
    }

    class SetupForm : Form
    {
        static readonly Color Paper = Color.FromArgb(250, 248, 244);
        static readonly Color Ink = Color.FromArgb(30, 30, 30);
        static readonly Color Muted = Color.FromArgb(110, 105, 98);
        static readonly Color OkColor = Color.FromArgb(46, 125, 50);
        static readonly Color ErrColor = Color.FromArgb(183, 28, 28);

        readonly Options opt;
        readonly Label info, status;
        readonly CheckBox desktopBox, autostartBox, launchBox;
        readonly ProgressBar bar;
        readonly Button goButton, closeButton;
        ReleaseInfo release;
        volatile bool cancelRequested;
        bool working;
        public int ExitCode = 1;

        // Mise en page en colonne (FlowLayoutPanel) : chaque élément prend la hauteur dont il a besoin, quelle que soit
        // l'échelle d'affichage de Windows (100 %, 150 %, 200 %…) ou la taille du texte. Plus aucune coordonnée en dur.
        readonly float scale;
        int S(int v) { return (int)Math.Round(v * scale); }

        static float ScreenScale()
        {
            try { using (Graphics g = Graphics.FromHwnd(IntPtr.Zero)) return Math.Max(1f, g.DpiX / 96f); }
            catch (Exception) { return 1f; }
        }

        Label MakeLabel(string text, int width, int gap)
        {
            Label l = new Label();
            l.Text = text;
            l.AutoSize = true;
            l.MinimumSize = new Size(width, 0);
            l.MaximumSize = new Size(width, 0);
            l.Margin = new Padding(0, 0, 0, gap);
            return l;
        }

        CheckBox MakeCheck(string text, bool on, int gap)
        {
            CheckBox c = new CheckBox();
            c.Text = text;
            c.Checked = on;
            c.AutoSize = true;
            c.Margin = new Padding(0, 0, 0, gap);
            return c;
        }

        Button MakeButton(string text)
        {
            Button b = new Button();
            b.Text = text;
            b.AutoSize = true;
            b.AutoSizeMode = AutoSizeMode.GrowOnly;
            b.MinimumSize = new Size(S(104), S(30));
            b.Padding = new Padding(S(8), 0, S(8), 0);
            b.Margin = new Padding(S(8), 0, 0, 0);
            return b;
        }

        string TargetPath() { return string.IsNullOrEmpty(opt.Target) ? Paths.DefaultTarget : Path.GetFullPath(opt.Target); }

        public SetupForm(Options o)
        {
            opt = o;
            float zoom = o.UiScale;
            scale = ScreenScale() * zoom;
            SuspendLayout();
            AutoScaleMode = AutoScaleMode.None;   // l'échelle est appliquée ici même (S), pas par WinForms
            Font = new Font("Segoe UI", 9.75F * zoom);
            Text = "Installer EncreSync";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Paper;
            ForeColor = Ink;
            AutoSize = true;
            AutoSizeMode = AutoSizeMode.GrowOnly;
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }

            int w = S(500);
            FlowLayoutPanel main = new FlowLayoutPanel();
            main.FlowDirection = FlowDirection.TopDown;
            main.WrapContents = false;
            main.AutoSize = true;
            main.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            main.Location = new Point(0, 0);
            main.Margin = new Padding(0);
            main.Padding = new Padding(S(28), S(14), S(28), S(18));

            Label title = MakeLabel("EncreSync", w, S(2));
            title.Font = new Font("Georgia", 20F * zoom);
            Label sub = MakeLabel("Ta reMarkable synchronisée par câble USB — sans cloud, sans abonnement", w, S(12));
            sub.ForeColor = Muted;
            info = MakeLabel("Recherche de la dernière version…", w, S(12));
            info.MinimumSize = new Size(w, S(40));
            desktopBox = MakeCheck("Créer un raccourci sur le Bureau", opt.Desktop, S(6));
            autostartBox = MakeCheck("Lancer EncreSync avec Windows (synchro dès que la tablette est branchée)", opt.Autostart, S(6));
            launchBox = MakeCheck("Ouvrir EncreSync à la fin de l'installation", !opt.NoLaunch, S(12));
            Label location = MakeLabel("Dossier : " + TargetPath() + "\r\nSans droits administrateur. Rien à installer d'autre : Python est inclus dans l'exe. " +
                                       "Tes notes, tes réglages et la tablette ne sont jamais touchés.", w, S(12));
            location.ForeColor = Muted;
            location.Font = new Font("Segoe UI", 8.25F * zoom);
            bar = new ProgressBar();
            bar.Size = new Size(w, S(16));
            bar.Margin = new Padding(0, 0, 0, S(8));
            bar.Maximum = 100;
            status = MakeLabel("", w, S(8));
            status.MinimumSize = new Size(w, S(40));

            goButton = MakeButton("Installer");
            goButton.Enabled = false;
            goButton.Click += delegate { if (release == null) Probe(); else RunInstall(); };
            closeButton = MakeButton("Fermer");
            closeButton.Click += delegate
            {
                if (working) { cancelRequested = true; SetStatus("Annulation…", Muted); }
                else Close();
            };
            FlowLayoutPanel buttons = new FlowLayoutPanel();
            buttons.FlowDirection = FlowDirection.RightToLeft;   // boutons alignés à droite
            buttons.WrapContents = false;
            buttons.AutoSize = true;
            buttons.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            buttons.MinimumSize = new Size(w, 0);
            buttons.Margin = new Padding(0);
            buttons.Controls.AddRange(new Control[] { closeButton, goButton });

            main.Controls.AddRange(new Control[] { title, sub, info, desktopBox, autostartBox, launchBox, location, bar, status, buttons });
            Controls.Add(main);
            AcceptButton = goButton;
            ResumeLayout(false);
            PerformLayout();
            Shown += delegate { if (opt.Screenshot == null) Probe(); };
            FormClosing += delegate (object s, FormClosingEventArgs e)
            {
                if (working) { e.Cancel = true; cancelRequested = true; SetStatus("Annulation…", Muted); }
            };
        }

        // --- Contrôle de mise en page (CI) : textes les plus longs possibles, puis vérification que rien ne déborde.
        public void FillSample()
        {
            info.Text = "EncreSync 1.3.1 est prêt à être installé (62 Mo).\r\nVersion actuellement installée : 1.3.0.";
            goButton.Text = "Mettre à jour";
            goButton.Enabled = true;
            SetStatus("Téléchargement impossible : vérifie ta connexion Internet puis réessaie. Rien n'a été modifié sur ton PC.", ErrColor);
            PerformLayout();
        }

        public string LayoutProblem()
        {
            List<string> problems = new List<string>();
            Check(this, problems);
            return problems.Count == 0 ? null : string.Join("\r\n", problems.ToArray());
        }

        void Check(Control parent, List<string> problems)
        {
            Rectangle client = ClientRectangle;
            List<Control> kids = new List<Control>();
            foreach (Control c in parent.Controls) if (c.Visible) kids.Add(c);
            for (int i = 0; i < kids.Count; i++)
            {
                Control c = kids[i];
                string name = c.GetType().Name + " « " + c.Text.Split('\r')[0] + " »";
                Rectangle r = RectangleToClient(c.RectangleToScreen(c.ClientRectangle));
                if (!client.Contains(r)) problems.Add(name + " dépasse de la fenêtre : " + r + " hors de " + client);
                if (c is Label || c is CheckBox || c is Button)
                {
                    Size need = c.GetPreferredSize(new Size(c.Width, 0));
                    if (need.Height > c.Height || (!(c is Label) && need.Width > c.Width)) problems.Add(name + " est coupé : " + need + " requis, " + c.Size + " disponible");
                }
                for (int j = i + 1; j < kids.Count; j++)
                    if (c.Bounds.IntersectsWith(kids[j].Bounds)) problems.Add(name + " chevauche " + kids[j].GetType().Name);
                Check(c, problems);
            }
        }

        void UI(Action a)
        {
            if (IsDisposed || !IsHandleCreated) return;
            try { BeginInvoke((MethodInvoker)delegate { a(); }); } catch (InvalidOperationException) { }
        }

        void SetStatus(string text, Color color)
        {
            status.Text = text;
            status.ForeColor = color;
        }

        // Recherche de la dernière version (on peut fermer la fenêtre pendant ce temps : rien n'est modifié).
        void Probe()
        {
            goButton.Enabled = false;
            bar.Style = ProgressBarStyle.Marquee;
            SetStatus("Connexion à GitHub…", Muted);
            Thread t = new Thread(delegate ()
            {
                ReleaseInfo rel = null;
                SetupException err = null;
                try { rel = new GitHubClient(BuildInfo.Repo).Latest(opt.Tag); }
                catch (SetupException e) { err = e; }
                catch (Exception e) { Log.Write(e.ToString()); err = new SetupException("Erreur inattendue : " + e.Message, "error"); }
                UI(delegate { ProbeDone(rel, err); });
            });
            t.IsBackground = true;
            t.Start();
        }

        void ProbeDone(ReleaseInfo rel, SetupException err)
        {
            bar.Style = ProgressBarStyle.Continuous;
            bar.Value = 0;
            string installed = Installer.InstalledVersion(TargetPath());
            goButton.Enabled = true;
            if (rel == null)
            {
                info.Text = installed != null ? "Version actuellement installée : " + installed + "." : "EncreSync n'est pas encore installé sur ce PC.";
                goButton.Text = "Réessayer";
                SetStatus(err != null ? err.Message : "Aucune version trouvée.", ErrColor);
                return;
            }
            release = rel;
            info.Text = string.Format("EncreSync {0} est prêt à être installé ({1:0} Mo).", rel.Version, rel.ZipSize / 1e6) +
                        (installed != null ? "\r\nVersion actuellement installée : " + installed + "." : "");
            goButton.Text = installed == null ? "Installer" : (installed == rel.Version ? "Réinstaller" : "Mettre à jour");
            SetStatus("", Muted);
            goButton.Focus();
        }

        void RunInstall()
        {
            working = true;
            cancelRequested = false;
            goButton.Enabled = false;
            desktopBox.Enabled = autostartBox.Enabled = launchBox.Enabled = false;
            closeButton.Text = "Annuler";
            opt.Desktop = desktopBox.Checked;
            opt.Autostart = autostartBox.Checked;
            opt.NoLaunch = !launchBox.Checked;
            ReleaseInfo rel = release;
            int last = -1;
            Thread t = new Thread(delegate ()
            {
                string version = null;
                SetupException err = null;
                try
                {
                    version = Installer.Run(opt, rel, delegate (int pct, string msg)
                    {
                        if (pct != last) { last = pct; Log.Write(pct + "% " + msg); }
                        UI(delegate { bar.Value = Math.Max(0, Math.Min(100, pct)); SetStatus(msg, Ink); });
                    }, delegate { return cancelRequested; });
                }
                catch (SetupException e) { err = e; Log.Write("Échec [" + e.Kind + "] " + e.Message); }
                catch (Exception e) { Log.Write(e.ToString()); err = new SetupException("Erreur inattendue : " + e.Message, "error"); }
                UI(delegate { InstallDone(version, err); });
            });
            t.IsBackground = true;
            t.Start();
        }

        void InstallDone(string version, SetupException err)
        {
            working = false;
            closeButton.Text = "Fermer";
            desktopBox.Enabled = autostartBox.Enabled = launchBox.Enabled = true;
            if (err == null)
            {
                ExitCode = 0;
                bar.Value = 100;
                SetStatus("✓ EncreSync " + version + " est installé" + (opt.NoLaunch ? "." : " et vient de s'ouvrir."), OkColor);
                info.Text = "Les prochaines mises à jour se font depuis EncreSync (Réglages › Mises à jour).\r\nTu peux supprimer cet installateur.";
                goButton.Visible = false;
                closeButton.Text = "Terminer";
                AcceptButton = closeButton;
                return;
            }
            bar.Value = 0;
            if (err.Kind == "cancel") SetStatus("Installation annulée : rien n'a été modifié.", Muted);
            else SetStatus(err.Message, ErrColor);
            goButton.Enabled = true;
            goButton.Text = "Réessayer";
            if (err.Kind == "access" || err.Kind == "none" || err.Kind == "offline") release = null;
        }
    }

    static class Program
    {
        static int SelfTest()
        {
            string tmp = Path.Combine(Path.GetTempPath(), "encresync-setup-selftest-" + Guid.NewGuid().ToString("N"));
            try
            {
                Dictionary<string, object> d = new JavaScriptSerializer().DeserializeObject("{\"tag_name\":\"v1.2.3\",\"assets\":[{\"name\":\"a\",\"size\":5}]}") as Dictionary<string, object>;
                if (d == null || Convert.ToString(d["tag_name"]) != "v1.2.3" || !(d["assets"] is object[])) return 10;
                Directory.CreateDirectory(tmp);
                string okZip = Path.Combine(tmp, "ok.zip");
                using (FileStream fs = new FileStream(okZip, FileMode.Create))
                using (ZipArchive z = new ZipArchive(fs, ZipArchiveMode.Create))
                using (StreamWriter w = new StreamWriter(z.CreateEntry("EncreSync/EncreSync.exe").Open())) w.Write("x");
                Installer.SafeExtract(okZip, Path.Combine(tmp, "out"));
                if (!File.Exists(Path.Combine(tmp, "out", "EncreSync", "EncreSync.exe"))) return 12;
                string badZip = Path.Combine(tmp, "bad.zip");
                using (FileStream fs = new FileStream(badZip, FileMode.Create))
                using (ZipArchive z = new ZipArchive(fs, ZipArchiveMode.Create))
                using (StreamWriter w = new StreamWriter(z.CreateEntry("../evil.txt").Open())) w.Write("x");
                bool refused = false;
                try { Installer.SafeExtract(badZip, Path.Combine(tmp, "out2")); }
                catch (SetupException) { refused = true; }
                if (!refused || File.Exists(Path.Combine(tmp, "evil.txt"))) return 13;
                if (Installer.VersionFromZipName("EncreSync-1.3.0-win64.zip") != "1.3.0" || Installer.VersionFromZipName("x.zip") != null) return 14;
                if ((ServicePointManager.SecurityProtocol & SecurityProtocolType.Tls12) == 0) return 15;
                if (BuildInfo.Repo.IndexOf('/') <= 0) return 16;
                return 0;
            }
            catch (Exception e) { Log.Write("selftest : " + e); return 1; }
            finally { try { if (Directory.Exists(tmp)) Directory.Delete(tmp, true); } catch (Exception) { } }
        }

        static void WriteResult(string path, bool ok, string version, SetupException err)
        {
            if (string.IsNullOrEmpty(path)) return;
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["ok"] = ok;
            d["version"] = version;
            d["error"] = err != null ? err.Message : null;
            d["kind"] = err != null ? err.Kind : null;
            try { File.WriteAllText(path, new JavaScriptSerializer().Serialize(d), Encoding.UTF8); } catch (Exception) { }
        }

        static int RunSilent(Options o)
        {
            int last = -1;
            try
            {
                string v = Installer.Run(o, null, delegate (int p, string m)
                {
                    if (p != last) { last = p; Log.Write(p + "% " + m); }
                }, delegate { return false; });
                WriteResult(o.ResultFile, true, v, null);
                return 0;
            }
            catch (SetupException e)
            {
                Log.Write("Échec [" + e.Kind + "] " + e.Message);
                WriteResult(o.ResultFile, false, null, e);
                return 2;
            }
            catch (Exception e)
            {
                Log.Write("Échec : " + e);
                WriteResult(o.ResultFile, false, null, new SetupException(e.Message, "error"));
                return 3;
            }
        }

        [STAThread]
        // Capture la fenêtre (sans réseau) et vérifie que rien n'est coupé ni ne se chevauche. Code 0 = mise en page correcte.
        static int Screenshot(Options o)
        {
            using (SetupForm f = new SetupForm(o))
            {
                f.ShowInTaskbar = false;
                f.StartPosition = FormStartPosition.Manual;
                f.Location = new Point(0, 0);
                f.Show();
                Application.DoEvents();
                f.FillSample();
                Application.DoEvents();
                string problem = f.LayoutProblem();
                using (Bitmap b = new Bitmap(f.Width, f.Height))
                {
                    f.DrawToBitmap(b, new Rectangle(0, 0, f.Width, f.Height));
                    b.Save(o.Screenshot, ImageFormat.Png);
                }
                File.WriteAllText(o.Screenshot + ".txt", problem ?? "OK", Encoding.UTF8);
                f.Close();
                return problem == null ? 0 : 1;
            }
        }

        static int Main(string[] args)
        {
            try { ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12 | (SecurityProtocolType)12288; }
            catch (NotSupportedException) { ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12; }
            Options o = Options.Parse(args);
            Log.Init();
            Log.Write("EncreSync-Setup " + BuildInfo.Version + " (" + BuildInfo.Repo + ")" + (o.Silent ? " silencieux" : "") + (o.SelfTest ? " auto-test" : ""));
            if (o.SelfTest) return SelfTest();
            if (o.Silent) return RunSilent(o);
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            if (o.Screenshot != null) return Screenshot(o);
            SetupForm f = new SetupForm(o);
            Application.Run(f);
            return f.ExitCode;
        }
    }
}
