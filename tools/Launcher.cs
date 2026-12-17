using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyVersion("0.4.0.0")]
[assembly: System.Reflection.AssemblyFileVersion("0.4.0.0")]
[assembly: System.Reflection.AssemblyInformationalVersion("0.4.0")]
class Launcher {
    [STAThread]
    static int Main(string[] args) {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        try {
            var info = new ProcessStartInfo(Path.Combine(root,"ui","PaperTranslate.exe"));
            info.WorkingDirectory = Path.Combine(root,"ui");
            info.UseShellExecute = false;
            info.EnvironmentVariables.Remove("PYTHONHOME");
            info.EnvironmentVariables.Remove("PYTHONPATH");
            if (args.Length==1 && args[0]=="--smoke-test") info.Arguments="--smoke-test";
            else if (args.Length==2 && args[0]=="--translate" &&
                     String.Equals(Path.GetExtension(args[1]), ".pdf", StringComparison.OrdinalIgnoreCase)
                     && File.Exists(args[1])) {
                info.Arguments="--translate \""+Path.GetFullPath(args[1])+"\"";
            }
            using (var app=Process.Start(info)) {
                app.WaitForExit();
                return app.ExitCode;
            }
        } catch (Exception error) {
            MessageBox.Show(error.Message,"Paper Translate");
            return 1;
        }
    }
}
