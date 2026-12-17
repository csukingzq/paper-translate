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
        if (!Enabled && (int?)Read(Prefs,"ExplorerMenu")!=0) Set(true);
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
        if(!Enabled) return "请先保存右键翻译设置。";
        var info=new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,@"WindowsPowerShell\v1.0\powershell.exe"))
        {
            WorkingDirectory=Bridge.Root,UseShellExecute=false, CreateNoWindow=true,
            ArgumentList={"-NoProfile","-NonInteractive","-Command",
                "$ErrorActionPreference='Stop'; Add-AppxPackage -Path (Join-Path $pwd 'Explorer.msix') -AllowUnsigned"}
        };
        using var process=Process.Start(info)!;
        await process.WaitForExitAsync();
        return process.ExitCode==0 ? "已注册一级菜单，必要时请重新登录。" : "系统未允许安装扩展。可用“显示更多选项”翻译。";
    }
}
