using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

#if BETA6
[assembly: System.Reflection.AssemblyVersion("0.2.0.10")]
[assembly: System.Reflection.AssemblyFileVersion("0.2.0.10")]
[assembly: System.Reflection.AssemblyInformationalVersion("0.2.0-beta.6")]
#elif BETA5
[assembly: System.Reflection.AssemblyVersion("0.2.0.9")]
[assembly: System.Reflection.AssemblyFileVersion("0.2.0.9")]
[assembly: System.Reflection.AssemblyInformationalVersion("0.2.0-beta.5")]
#elif BETA4
[assembly: System.Reflection.AssemblyVersion("0.2.0.8")]
[assembly: System.Reflection.AssemblyFileVersion("0.2.0.8")]
[assembly: System.Reflection.AssemblyInformationalVersion("0.2.0-beta.4")]
#elif BETA3
[assembly: System.Reflection.AssemblyVersion("0.2.0.7")]
[assembly: System.Reflection.AssemblyFileVersion("0.2.0.7")]
[assembly: System.Reflection.AssemblyInformationalVersion("0.2.0-beta.3")]
#elif BETA2
[assembly: System.Reflection.AssemblyVersion("0.2.0.6")]
[assembly: System.Reflection.AssemblyFileVersion("0.2.0.6")]
[assembly: System.Reflection.AssemblyInformationalVersion("0.2.0-beta.2")]
#else
[assembly: System.Reflection.AssemblyVersion("0.1.1.0")]
[assembly: System.Reflection.AssemblyFileVersion("0.1.1.0")]
#endif

class Launcher {
    [STAThread]
    static int Main(string[] args) {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        bool smoke = Array.IndexOf(args, "--smoke-test") >= 0;
        try {
            var info = new ProcessStartInfo(Path.Combine(root, "python", "pythonw.exe"));
            info.WorkingDirectory = root;
            info.Arguments = "-s -B desktop.py" + (smoke ? " --smoke-test" : "");
            info.UseShellExecute = false;
            info.EnvironmentVariables.Remove("PYTHONHOME");
            info.EnvironmentVariables.Remove("PYTHONPATH");
            using (var app = Process.Start(info)) {
                app.WaitForExit();
                return app.ExitCode;
            }
        } catch (Exception error) {
            MessageBox.Show(error.Message, "Paper Translate");
            return 1;
        }
    }
}
