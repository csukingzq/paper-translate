using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyVersion("0.1.1.0")]
[assembly: System.Reflection.AssemblyFileVersion("0.1.1.0")]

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
