using Microsoft.Win32;
using System.Diagnostics;
using System.Runtime.InteropServices;

namespace PaperTranslate;

internal static class Explorer
{
    private const string Prefs=@"Software\PaperTranslate";
    private const string Verb=@"Software\Classes\SystemFileAssociations\.pdf\shell\PaperTranslate";
    private static readonly string Exe=Path.Combine(Bridge.Root,"Paper Translate.exe");
    private static readonly string Command="\""+Exe+"\" --translate \"%1\"";
    private static object? Read(string key,string name) => Registry.GetValue(@"HKEY_CURRENT_USER\"+key,name,null);
    public static bool Enabled => (string?)Read(Verb+@"\command","")==Command;
    public static bool ModernAvailable => OperatingSystem.IsWindowsVersionAtLeast(10,0,22000);
    public static string Status() => !Enabled ? "未注册此文件夹中的程序" :
        ModernAvailable ? "经典菜单已启用 · 右键选择“显示更多选项”" : "已启用“翻译 PDF”";
    [DllImport("shell32.dll")]
    private static extern void SHChangeNotify(int id, uint flags, IntPtr a, IntPtr b);

    public static void Ensure()
    {
        if ((int?)Read(Prefs,"ExplorerMenu")!=0 &&
            (!Enabled || (string?)Read(Prefs,"Executable")!=Exe)) Set(true);
    }
    public static void Set(bool enabled)
    {
        using var prefs=Registry.CurrentUser.CreateSubKey(Prefs);
        if (enabled)
        {
            using var verb=Registry.CurrentUser.CreateSubKey(Verb);
            verb.SetValue("", "翻译 PDF");
            verb.SetValue("Icon", "\""+Exe+"\",0");
            verb.SetValue("MultiSelectModel","Single");
            using var action=verb.CreateSubKey("command");
            action.SetValue("",Command);
            prefs.SetValue("Executable",Exe);
        }
        else if (Enabled)
        {
            Registry.CurrentUser.DeleteSubKey(Verb+@"\command",false);
            Registry.CurrentUser.DeleteSubKey(Verb,false);
            prefs.DeleteValue("Executable",false);
        }
        prefs.SetValue("ExplorerMenu",enabled?1:0);
        SHChangeNotify(0x08000000,0,IntPtr.Zero,IntPtr.Zero);
    }

    public static async Task<string> InstallModern()
    {
        if (!Enabled) return "请先启用右键翻译。";
        // Only this explicit opt-in installs the packaged shell extension.
        // The translator and file handlers run as the current user.
        var package=Path.Combine(Bridge.Root,"Explorer.msix");
        if (!File.Exists(package)) return "找不到 Explorer.msix，请完整解压软件包。";
        var literal=package.Replace("'","''");
        var cmd="$ErrorActionPreference='Stop'; Add-AppxPackage -Path '"+literal+"' -AllowUnsigned";
        var info=new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,@"WindowsPowerShell\v1.0\powershell.exe"))
        {
            WorkingDirectory=Environment.SystemDirectory, UseShellExecute=true, Verb="runas",
            ArgumentList={"-NoProfile","-NonInteractive","-Command",cmd}
        };
        using var process=Process.Start(info)!;
        await process.WaitForExitAsync();
        return process.ExitCode==0 ? "已注册一级菜单，必要时请重新登录。" : "系统未允许安装扩展。可用“显示更多选项”翻译。";
    }
}
