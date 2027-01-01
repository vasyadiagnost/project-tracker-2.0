// Build with windows_setup.py and the reviewed portable archive. No installer service.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32.SafeHandles;

[assembly: AssemblyTitle("Project Tracker 2.0 — распаковка")]
[assembly: AssemblyProduct("Project Tracker 2.0")]
[assembly: AssemblyVersion("2.0.0.1")]

internal sealed class SetupError : Exception
{
    internal SetupError(string message) : base(message) { }
}

internal static class Portable
{
    internal const string Name = "ProjectTracker";
    private const string Prefix = Name + "/";
    private const string Manifest = "MANIFEST.sha256";
    private const string Invalid = "Проверка комплекта не пройдена. Получите новую копию распаковщика из доверенного источника.";
    private const string Location = "Выберите существующую папку на локальном диске без ссылок и перенаправлений.";
    private const string Occupied = "Папка ProjectTracker или файл с таким именем уже существует. Выберите другое расположение.";
    private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
    private static readonly Regex Device = new Regex(@"^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|CLOCK\$|(?:COM|LPT)[0-9¹²³])$",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly Regex Blocked = new Regex(@"\.(bat|cmd|ps1|reg|com|vbs|scr|msi|hta|lnk|url|psm1|env|db|sqlite3?|ptbackup|log|key|pfx|p12|pem|dpapi|sealed|pyc?)$",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    [StructLayout(LayoutKind.Sequential)]
    private struct SecurityAttributes
    {
        public int Length;
        public IntPtr Descriptor;
        public int Inherit;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct FileInfo
    {
        public uint Attributes;
        public System.Runtime.InteropServices.ComTypes.FILETIME Created, Access, Written;
        public uint Volume, High, Low, Links, IndexHigh, IndexLow;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool CreateDirectory(string path, ref SecurityAttributes attributes);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateFile(string path, uint access, uint share, IntPtr security,
        uint disposition, uint flags, IntPtr template);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInfo info);

    private static void Check(bool valid)
    {
        if (!valid) throw new SetupError(Invalid);
    }

    private static string Digest(Stream stream)
    {
        using (SHA256 hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    private static void DirectoryOnly(string path)
    {
        FileAttributes flags = File.GetAttributes(path);
        if ((flags & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != FileAttributes.Directory)
            throw new SetupError(Location);
    }

    private static void NotPresent(string path)
    {
        try { File.GetAttributes(path); }
        catch (FileNotFoundException) { return; }
        throw new SetupError(Occupied);
    }

    private static string Parent(string raw)
    {
        if (String.IsNullOrEmpty(raw) || !Regex.IsMatch(raw, @"^[A-Za-z]:\\") || raw.IndexOf(':', 2) >= 0)
            throw new SetupError(Location);
        string parent = Path.GetFullPath(raw);
        string root = Path.GetPathRoot(parent);
        if (parent.Length > root.Length) parent = parent.TrimEnd('\\');
        DriveType type = new DriveInfo(root).DriveType;
        if (type != DriveType.Fixed && type != DriveType.Removable) throw new SetupError(Location);
        string path = root;
        DirectoryOnly(path);
        foreach (string part in parent.Substring(root.Length).Split(new char[] {'\\'}, StringSplitOptions.RemoveEmptyEntries))
        {
            path = Path.Combine(path, part);
            DirectoryOnly(path);
        }
        return parent;
    }

    private static void ValidateName(string name)
    {
        Check(name.Length > 0 && name.Length < 240 && name.IndexOf('\\') < 0 && !Blocked.IsMatch(name));
        Check(name.StartsWith("_internal/", StringComparison.Ordinal) || name.StartsWith("docs/", StringComparison.Ordinal)
            || name.StartsWith("MAX/", StringComparison.Ordinal) || name == Name + ".exe" || name == Manifest
            || (name.IndexOf('/') < 0 && (name.EndsWith(".md") || name.EndsWith(".txt"))));
        if (name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
            Check(name == Name + ".exe" || name == "MAX/ProjectTrackerMax.exe"
                || name == "MAX/_internal/playwright/driver/node.exe");
        foreach (string part in name.Split('/'))
            Check(part.Length > 0 && part == part.Trim() && !part.EndsWith(".", StringComparison.Ordinal)
                && !Device.IsMatch(part.Split('.')[0].TrimEnd()) && part.IndexOfAny(Path.GetInvalidFileNameChars()) < 0);
    }

    // The staging directory is exclusive. Its children inherit a user-only ACL.
    private static void CreateStage(string path)
    {
        var acl = new DirectorySecurity();
        acl.SetAccessRuleProtection(true, false);
        using (var user = WindowsIdentity.GetCurrent())
            acl.AddAccessRule(new FileSystemAccessRule(user.User, FileSystemRights.FullControl,
                InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None,
                AccessControlType.Allow));
        GCHandle descriptor = GCHandle.Alloc(acl.GetSecurityDescriptorBinaryForm(), GCHandleType.Pinned);
        try
        {
            var attributes = new SecurityAttributes { Length = Marshal.SizeOf(typeof(SecurityAttributes)),
                Descriptor = descriptor.AddrOfPinnedObject() };
            if (!CreateDirectory(path, ref attributes)) throw new SetupError("Не удалось создать временную папку. Выберите доступную для записи папку на локальном диске.");
        }
        finally { descriptor.Free(); }
    }

    private static Dictionary<string, string> ReadArchive(ZipArchive zip, string stage)
    {
        var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var folders = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        long total = 0;
        Check(zip.Entries.Count == Payload.Count);
        foreach (ZipArchiveEntry entry in zip.Entries)
        {
            Check(entry.FullName.StartsWith(Prefix, StringComparison.Ordinal) && entry.Length >= 0);
            string name = entry.FullName.Substring(Prefix.Length);
            ValidateName(name);
            Check(names.Add(name) && !folders.Contains(name));
            for (int i = name.IndexOf('/'); i >= 0; i = name.IndexOf('/', i + 1))
            {
                string folder = name.Substring(0, i);
                Check(!names.Contains(folder));
                folders.Add(folder);
            }
            if (stage.Length + 1 + name.Length >= 248)
                throw new SetupError("Путь слишком длинный. Выберите папку ближе к корню диска.");
            total = checked(total + entry.Length);
        }
        Check(total == Payload.Expanded && names.Contains(Name + ".exe") && names.Contains("MAX/ProjectTrackerMax.exe"));
        var list = zip.GetEntry(Prefix + Manifest);
        Check(list != null && list.Length > 0 && list.Length <= 4 * 1024 * 1024);
        var hashes = new Dictionary<string, string>(StringComparer.Ordinal);
        using (var memory = new MemoryStream())
        {
            using (var input = list.Open()) input.CopyTo(memory);
            string[] lines = Utf8.GetString(memory.ToArray()).Split('\n');
            Check(lines.Length == Payload.Count && lines[lines.Length-1] == "");
            for (int n = 0; n < lines.Length-1; ++n)
            {
                Check(Regex.IsMatch(lines[n], @"^[a-f0-9]{64}  .+\z"));
                string name = lines[n].Substring(66);
                Check(names.Contains(name) && name != Manifest);
                hashes.Add(name, lines[n].Substring(0, 64));
            }
            memory.Position = 0;
            hashes.Add(Manifest, Digest(memory));
        }
        return hashes;
    }

    private static void VerifyFile(string path, long length, string digest)
    {
        using (var input = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            FileInfo info;
            Check(GetFileInformationByHandle(input.SafeFileHandle, out info) && info.Links == 1
                && (info.Attributes & (uint)(FileAttributes.Directory | FileAttributes.ReparsePoint)) == 0
                && input.Length == length && Digest(input) == digest);
        }
    }

    // Clean up only the exact files and folders this invocation created.
    private static void Cleanup(string stage, List<string> files, List<string> directories)
    {
        DirectoryOnly(stage);
        foreach (string dir in directories) DirectoryOnly(dir);
        foreach (string file in files)
        {
            Check((File.GetAttributes(file) & (FileAttributes.Directory | FileAttributes.ReparsePoint)) == 0);
            File.Delete(file);
        }
        for (int i = directories.Count-1; i >= 0; --i) Directory.Delete(directories[i], false);
        Directory.Delete(stage, false);
    }

    private static void Extract(ZipArchive zip, string parent, bool verify, IProgress<int> progress)
    {
        string target = Path.Combine(parent, Name);
        if (!verify)
        {
            string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (!String.IsNullOrEmpty(local) && (target + "\\").StartsWith(Path.Combine(local, Name) + "\\",
                    StringComparison.OrdinalIgnoreCase))
                throw new SetupError("Выберите папку вне профиля данных Project Tracker.");
            NotPresent(target);
        }
        string stage = Path.Combine(parent, ".pt-" + Guid.NewGuid().ToString("N"));
        var hashes = ReadArchive(zip, stage);
        var files = new List<string>();
        var directories = new List<string>();
        var known = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        bool published = false;
        CreateStage(stage);
        try
        {
            int previous = 0;
            foreach (ZipArchiveEntry entry in zip.Entries)
            {
                string name = entry.FullName.Substring(Prefix.Length);
                string file = Path.GetFullPath(Path.Combine(stage, name.Replace('/', '\\')));
                Check(file.StartsWith(stage + "\\", StringComparison.OrdinalIgnoreCase));
                DirectoryOnly(stage);
                string dir = stage;
                string[] parts = name.Split('/');
                for (int n = 0; n < parts.Length - 1; n++)
                {
                    dir = Path.Combine(dir, parts[n]);
                    if (known.Add(dir))
                    {
                        NotPresent(dir);
                        Directory.CreateDirectory(dir);
                        directories.Add(dir);
                    }
                    DirectoryOnly(dir);
                }
                using (var output = new FileStream(file, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    files.Add(file);
                    using (var input = entry.Open()) input.CopyTo(output);
                    output.Flush();
                }
                VerifyFile(file, entry.Length, hashes[name]);
                int percent = 5 + files.Count * 94 / Payload.Count;
                if (progress != null && percent > previous) progress.Report(percent);
                previous = percent;
            }
            if (!verify)
            {
                DirectoryOnly(stage);
                NotPresent(target);
                Directory.Move(stage, target); // same parent, never replace an existing destination
                published = true;
            }
        }
        finally { if (!published) Cleanup(stage, files, directories); }
    }

    internal static void Run(string path, bool verify, IProgress<int> progress)
    {
        string parent = Parent(path);
        // Hold the destination directory open without FILE_SHARE_DELETE until publication.
        using (var held = CreateFile(parent, 0, 3, IntPtr.Zero, 3, 0x02200000, IntPtr.Zero))
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("Portable.zip"))
        {
            FileInfo info;
            if (held.IsInvalid || !GetFileInformationByHandle(held, out info)
                || (info.Attributes & (uint)FileAttributes.ReparsePoint) != 0) throw new SetupError(Location);
            Check(stream != null && stream.Length == Payload.Length && Digest(stream) == Payload.SHA256);
            if (progress != null) progress.Report(5);
            stream.Position = 0;
            using (var zip = new ZipArchive(stream, ZipArchiveMode.Read, true, Utf8))
                Extract(zip, parent, verify, progress);
        }
    }
}

internal sealed class SetupWindow : Form
{
    private readonly TextBox parent = new TextBox();
    private readonly Button browse = new Button();
    private readonly Button extract = new Button();
    private readonly Button close = new Button();
    private readonly Label status = new Label();
    private readonly ProgressBar bar = new ProgressBar();
    private readonly Color ink = Color.FromArgb(25, 50, 56);
    private readonly Color accent = Color.FromArgb(0, 100, 92);
    private bool working;

    private void Place(Control c, string text, int x, int y, int width, int height)
    {
        c.Text = text;
        c.SetBounds(x, y, width, height);
        Controls.Add(c);
    }

    internal SetupWindow()
    {
        Text = "Project Tracker 2.0 · Windows x64";
        Font = new Font("Segoe UI", 10F);
        AutoScaleMode = AutoScaleMode.Dpi;
        ForeColor = ink;
        BackColor = Color.White;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        ClientSize = new Size(640, 396);
        var title = new Label { Font = new Font(Font.FontFamily, 17F, FontStyle.Bold), ForeColor = accent };
        Place(title, "Распаковка Project Tracker 2.0", 24, 21, 593, 42);
        Place(new Label(), "Выберите расположение для новой папки ProjectTracker.\nСуществующие файлы и рабочие данные останутся на месте.", 25, 71, 590, 59);
        Place(new Label(), "&Распаковать в", 25, 137, 580, 25);
        parent.ReadOnly = true;
        parent.AccessibleName = "Путь к новой папке ProjectTracker";
        Place(parent, "", 25, 166, 462, 33);
        Place(browse, "&Выбрать…", 499, 162, 116, 35);
        Place(status, "После распаковки откройте ProjectTracker.exe вручную.\nПрава администратора не нужны.", 25, 217, 590, 66);
        Place(bar, "", 25, 292, 590, 9);
        Place(close, "Закрыть", 310, 329, 125, 40);
        Place(extract, "Распаковать", 448, 329, 167, 40);
        extract.BackColor = accent;
        extract.ForeColor = Color.White;
        extract.FlatStyle = FlatStyle.Flat;
        extract.Enabled = false;
        AcceptButton = browse;
        CancelButton = close;
        close.Click += delegate { Close(); };
        browse.Click += delegate
        {
            using (var picker = new FolderBrowserDialog())
            {
                picker.Description = "В выбранной папке будет создана новая папка ProjectTracker.";
                picker.ShowNewFolderButton = false;
                if (picker.ShowDialog(this) != DialogResult.OK) return;
                parent.Text = Path.Combine(picker.SelectedPath, Portable.Name);
                parent.Tag = picker.SelectedPath;
                parent.SelectionStart = parent.Text.Length;
                parent.ScrollToCaret();
                status.ForeColor = ink;
                status.Text = "Распаковщик проверит контрольную сумму архива и каждого файла.\nГотовая папка появится после успешной проверки.";
                extract.Enabled = true;
                AcceptButton = extract;
                extract.Focus();
            }
        };
        FormClosing += delegate(object sender, FormClosingEventArgs e) { if (working) e.Cancel = true; };
        extract.Click += Extract;
    }

    private async void Extract(object sender, EventArgs e)
    {
        if (working || parent.Tag == null) return;
        working = true;
        browse.Enabled = close.Enabled = extract.Enabled = false;
        string root = (string)parent.Tag;
        var progress = new Progress<int>(delegate(int n) { if (working) bar.Value = n; });
        status.Text = "Распаковка и проверка файлов…";
        try
        {
            await Task.Run(delegate { Portable.Run(root, false, progress); });
            bar.Value = 100;
            status.ForeColor = accent;
            status.Text = "Готово. Все файлы проверены.\nОткройте ProjectTracker.exe в созданной папке ProjectTracker.";
            AcceptButton = close;
        }
        catch (Exception error)
        {
            status.ForeColor = Color.FromArgb(153, 43, 42);
            status.Text = error is SetupError ? error.Message :
                "Распаковка не завершена. Проверьте свободное место и права на запись. Выберите другую папку или получите новую копию.";
            bar.Value = 0;
            browse.Enabled = true;
            AcceptButton = browse;
        }
        finally { working = false; close.Enabled = true; }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length != 0)
        {
            if (args.Length != 1 || args[0] != "--verify") return 2;
            try { Portable.Run(Path.GetTempPath(), true, null); return 0; }
            catch { return 1; }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var user = WindowsIdentity.GetCurrent())
            if (new WindowsPrincipal(user).IsInRole(WindowsBuiltInRole.Administrator))
            {
                MessageBox.Show("Запустите распаковщик от обычного пользователя без повышения прав.",
                    "Project Tracker", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return 3;
            }
        Application.Run(new SetupWindow());
        return 0;
    }
}
