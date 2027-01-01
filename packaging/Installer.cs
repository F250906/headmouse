using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class InstallerProgram
{
    private const string AppName = "HandsFreeControl";
    internal const string DisplayName = "头控鼠标";
    private const string PayloadResource = "HandsFreeControl.Payload.zip";
    private const uint TokenQuery = 0x0008;
    private const int TokenIntegrityLevel = 25;

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length == 2 && args[0] == "--self-test")
        {
            return SelfTest(args[1]);
        }

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (IsLowIntegrity())
        {
            MessageBox.Show(
                "当前安装程序由受限应用启动，无法写入安装目录。\n\n" +
                "请关闭此窗口，在 Windows 文件资源管理器中找到安装包并双击运行。\n" +
                "不要从 Codex 的文件预览或“打开”按钮启动。",
                DisplayName, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 3;
        }
        Application.Run(new InstallerWindow());
        return InstallerWindow.ExitCode;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct SidAndAttributes
    {
        internal IntPtr Sid;
        internal uint Attributes;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct TokenMandatoryLabel
    {
        internal SidAndAttributes Label;
    }

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool OpenProcessToken(IntPtr processHandle, uint desiredAccess, out IntPtr tokenHandle);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool GetTokenInformation(
        IntPtr tokenHandle, int tokenInformationClass, IntPtr tokenInformation,
        int tokenInformationLength, out int returnLength);

    [DllImport("advapi32.dll")]
    private static extern IntPtr GetSidSubAuthorityCount(IntPtr sid);

    [DllImport("advapi32.dll")]
    private static extern IntPtr GetSidSubAuthority(IntPtr sid, uint subAuthority);

    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);

    private static bool IsLowIntegrity()
    {
        IntPtr token = IntPtr.Zero;
        IntPtr buffer = IntPtr.Zero;
        try
        {
            if (!OpenProcessToken(Process.GetCurrentProcess().Handle, TokenQuery, out token)) return false;
            int size;
            GetTokenInformation(token, TokenIntegrityLevel, IntPtr.Zero, 0, out size);
            if (size <= 0) return false;
            buffer = Marshal.AllocHGlobal(size);
            if (!GetTokenInformation(token, TokenIntegrityLevel, buffer, size, out size)) return false;
            TokenMandatoryLabel label = (TokenMandatoryLabel)Marshal.PtrToStructure(
                buffer, typeof(TokenMandatoryLabel));
            byte count = Marshal.ReadByte(GetSidSubAuthorityCount(label.Label.Sid));
            if (count == 0) return false;
            int integrityRid = Marshal.ReadInt32(GetSidSubAuthority(label.Label.Sid, (uint)(count - 1)));
            return integrityRid < 0x2000;
        }
        catch
        {
            return false;
        }
        finally
        {
            if (buffer != IntPtr.Zero) Marshal.FreeHGlobal(buffer);
            if (token != IntPtr.Zero) CloseHandle(token);
        }
    }

    private static Stream OpenPayload()
    {
        Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(PayloadResource);
        if (stream == null)
        {
            throw new InvalidOperationException("安装数据缺失。请重新下载安装包。");
        }
        return stream;
    }

    private static void ExtractPayload(string destination)
    {
        Directory.CreateDirectory(destination);
        string zipPath = Path.Combine(destination, ".payload.zip");
        using (Stream source = OpenPayload())
        using (FileStream target = File.Create(zipPath))
        {
            source.CopyTo(target);
        }
        ZipFile.ExtractToDirectory(zipPath, destination);
        File.Delete(zipPath);
    }

    private static int SelfTest(string destination)
    {
        try
        {
            ExtractPayload(destination);
            string appRoot = Path.Combine(destination, AppName);
            string exe = Path.Combine(appRoot, AppName + ".exe");
            string result = Path.Combine(destination, "installer-self-test.json");
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = exe;
            info.Arguments = "--self-test \"" + result + "\"";
            info.WorkingDirectory = appRoot;
            info.UseShellExecute = false;
            using (Process process = Process.Start(info))
            {
                process.WaitForExit();
                return process.ExitCode;
            }
        }
        catch (Exception error)
        {
            File.WriteAllText(Path.Combine(destination, "installer-self-test-error.txt"), error.ToString());
            return 1;
        }
    }

    internal static string Install()
    {
        if (Process.GetProcessesByName(AppName).Length > 0)
        {
            throw new InvalidOperationException("头控鼠标正在运行。请先退出程序，再重新运行安装包。");
        }

        string programsRoot = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs");
        string installRoot = Path.Combine(programsRoot, AppName);
        string stageRoot = Path.Combine(programsRoot, ".HandsFreeControl-install-" + Process.GetCurrentProcess().Id);
        string backupRoot = Path.Combine(programsRoot, ".HandsFreeControl-backup-" + Process.GetCurrentProcess().Id);
        Directory.CreateDirectory(programsRoot);

        try
        {
            DeleteDirectory(stageRoot);
            DeleteDirectory(backupRoot);
            ExtractPayload(stageRoot);
            string sourceRoot = Path.Combine(stageRoot, AppName);
            string sourceExe = Path.Combine(sourceRoot, AppName + ".exe");
            if (!File.Exists(sourceExe))
            {
                throw new InvalidDataException("安装数据不完整：找不到主程序。");
            }

            if (Directory.Exists(installRoot))
            {
                Directory.Move(installRoot, backupRoot);
            }
            try
            {
                Directory.Move(sourceRoot, installRoot);
            }
            catch
            {
                if (!Directory.Exists(installRoot) && Directory.Exists(backupRoot))
                {
                    Directory.Move(backupRoot, installRoot);
                }
                throw;
            }
            DeleteDirectory(backupRoot);

            string exe = Path.Combine(installRoot, AppName + ".exe");
            CreateShortcuts(exe, installRoot);
            RegisterUninstaller(exe, installRoot);
            RefreshIcons();
            ProcessStartInfo launch = new ProcessStartInfo(exe);
            launch.WorkingDirectory = installRoot;
            Process.Start(launch);
            return installRoot;
        }
        finally
        {
            DeleteDirectory(stageRoot);
        }
    }

    private static void DeleteDirectory(string path)
    {
        if (Directory.Exists(path))
        {
            Directory.Delete(path, true);
        }
    }

    private static void CreateShortcuts(string exe, string installRoot)
    {
        string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        string programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        string[] legacy = {
            "\u72D7.2 \u514D\u624B\u63A7\u5236.lnk",
            "\u72D7.2 \u5934\u63A7\u6F14\u793A.lnk",
            "\u514D\u624B\u63A7\u5236.lnk"
        };
        foreach (string name in legacy)
        {
            TryDeleteFile(Path.Combine(desktop, name));
            TryDeleteFile(Path.Combine(programs, name));
        }

        Type shellType = Type.GetTypeFromProgID("WScript.Shell");
        if (shellType == null)
        {
            throw new InvalidOperationException("Windows 快捷方式组件不可用。");
        }
        dynamic shell = Activator.CreateInstance(shellType);
        string[] shortcutPaths = {
            Path.Combine(desktop, DisplayName + ".lnk"),
            Path.Combine(programs, DisplayName + ".lnk")
        };
        foreach (string shortcutPath in shortcutPaths)
        {
            dynamic shortcut = shell.CreateShortcut(shortcutPath);
            shortcut.TargetPath = exe;
            shortcut.WorkingDirectory = installRoot;
            shortcut.IconLocation = exe + ",0";
            shortcut.Description = DisplayName;
            shortcut.Save();
        }
    }

    private static void TryDeleteFile(string path)
    {
        try { if (File.Exists(path)) File.Delete(path); }
        catch { }
    }

    private static void RegisterUninstaller(string exe, string installRoot)
    {
        const string keyPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\HandsFreeControl";
        using (RegistryKey key = Registry.CurrentUser.CreateSubKey(keyPath))
        {
            key.SetValue("DisplayName", DisplayName);
            key.SetValue("DisplayVersion", "1.1.0");
            key.SetValue("Publisher", "Python 课程设计");
            key.SetValue("DisplayIcon", exe);
            key.SetValue("InstallLocation", installRoot);
            key.SetValue("UninstallString", "\"" + Path.Combine(installRoot, "uninstall.cmd") + "\"");
            key.SetValue("NoModify", 1, RegistryValueKind.DWord);
            key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
    }

    private static void RefreshIcons()
    {
        string refresh = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "ie4uinit.exe");
        if (!File.Exists(refresh)) return;
        try
        {
            ProcessStartInfo info = new ProcessStartInfo(refresh, "-show");
            info.CreateNoWindow = true;
            info.UseShellExecute = false;
            using (Process process = Process.Start(info)) { process.WaitForExit(); }
        }
        catch { }
    }

    internal static string LogPath
    {
        get {
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "HandsFreeControl", "install.log");
        }
    }
}

internal sealed class InstallerWindow : Form
{
    internal static int ExitCode = 1;
    private readonly Label status;
    private readonly ProgressBar progress;

    internal InstallerWindow()
    {
        Text = "安装头控鼠标";
        ClientSize = new Size(430, 145);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        MinimizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(12, 18, 22);

        status = new Label();
        status.Text = "正在准备安装，请稍候……";
        status.ForeColor = Color.White;
        status.Font = new Font("Microsoft YaHei UI", 11F, FontStyle.Regular);
        status.AutoSize = false;
        status.Location = new Point(30, 27);
        status.Size = new Size(370, 30);
        Controls.Add(status);

        progress = new ProgressBar();
        progress.Style = ProgressBarStyle.Marquee;
        progress.MarqueeAnimationSpeed = 28;
        progress.Location = new Point(30, 76);
        progress.Size = new Size(370, 20);
        Controls.Add(progress);

        Shown += StartInstall;
    }

    private void StartInstall(object sender, EventArgs args)
    {
        BackgroundWorker worker = new BackgroundWorker();
        worker.DoWork += delegate(object s, DoWorkEventArgs e) { e.Result = InstallerProgram.Install(); };
        worker.RunWorkerCompleted += InstallCompleted;
        worker.RunWorkerAsync();
    }

    private void InstallCompleted(object sender, RunWorkerCompletedEventArgs args)
    {
        if (args.Error != null)
        {
            string logMessage;
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(InstallerProgram.LogPath));
                File.WriteAllText(InstallerProgram.LogPath, args.Error.ToString());
                logMessage = "\n\n日志：" + InstallerProgram.LogPath;
            }
            catch
            {
                logMessage = "\n\n安装日志也无法写入；这通常表示程序从受限环境启动。";
            }
            MessageBox.Show(
                "安装失败：\n\n" + args.Error.Message + logMessage,
                InstallerProgram.DisplayName, MessageBoxButtons.OK, MessageBoxIcon.Error);
            ExitCode = 1;
        }
        else
        {
            status.Text = "安装完成";
            MessageBox.Show(
                "安装完成。桌面已创建“头控鼠标”快捷方式。",
                InstallerProgram.DisplayName, MessageBoxButtons.OK, MessageBoxIcon.Information);
            ExitCode = 0;
        }
        Close();
    }
}
