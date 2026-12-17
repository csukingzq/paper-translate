using Microsoft.UI.Xaml;

namespace PaperTranslate;

public partial class App : Application
{
    private MainWindow? window;
    public App()
    {
        InitializeComponent();
        UnhandledException += (_, e) =>
        {
            if (Environment.GetCommandLineArgs().Contains("--smoke-test"))
                File.WriteAllText(Path.Combine(Path.GetTempPath(), "pt-smoke-error.txt"), e.Message+" | "+e.Exception.ToString());
        };
    }
    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        window = new MainWindow();
        window.Activate();
    }
}
