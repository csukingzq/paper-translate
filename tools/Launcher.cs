using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyVersion("0.3.0.14")]
[assembly: System.Reflection.AssemblyFileVersion("0.3.0.14")]
[assembly: System.Reflection.AssemblyInformationalVersion("0.3.0")]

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
            info.EnvironmentVariables.Remove("PAPER_TRANSLATE_FILE");
            if (!smoke && args.Length == 2 && args[0] == "--translate" &&
                    String.Equals(Path.GetExtension(args[1]), ".pdf", StringComparison.OrdinalIgnoreCase)) {
                info.EnvironmentVariables["PAPER_TRANSLATE_FILE"] = Path.GetFullPath(args[1]);
            }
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
