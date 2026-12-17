using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media.Imaging;
using Microsoft.UI.Windowing;
using System.Diagnostics;
using System.Text.Json.Nodes;
using Windows.ApplicationModel.DataTransfer;
using Windows.Graphics.Imaging;
using Windows.Storage;
using Windows.Storage.Pickers;
using System.Runtime.InteropServices.WindowsRuntime;

namespace PaperTranslate;

public sealed partial class MainWindow : Window
{
    private readonly Bridge engine = new();
    private JsonObject config = new();
    private readonly string[] formats = { "mono", "dual", "both" };
    private string? file, output;
    private bool busy, cancelled, asking;
    private readonly string[] args = Environment.GetCommandLineArgs();
    private bool Smoke => args.Contains("--smoke-test");

    public MainWindow()
    {
        InitializeComponent();
        AppWindow.SetIcon(Path.Combine(AppContext.BaseDirectory, "Paper.ico"));
        var dpi = GetDpiForWindow(WinRT.Interop.WindowNative.GetWindowHandle(this)) / 96.0;
        AppWindow.ResizeClient(new Windows.Graphics.SizeInt32((int)(528*dpi), (int)(389*dpi)));
        AppWindow.Closing += (_, e) =>
        {
            if (!busy) return;
            e.Cancel = true;
            if (!asking) ConfirmClose();
        };
        Surface.Loaded += Ready;
    }
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern uint GetDpiForWindow(IntPtr window);

    private async void ConfirmClose()
    {
        asking = true;
        var confirm = new ContentDialog { XamlRoot=Surface.XamlRoot, Title="停止翻译并退出？",
            PrimaryButtonText="停止并退出", CloseButtonText="继续翻译" };
        var answer = await confirm.ShowAsync();
        asking = false;
        if (answer == ContentDialogResult.Primary) { engine.Cancel(); busy=false; Close(); }
    }

    private async void Ready(object sender, RoutedEventArgs e)
    {
        Surface.Loaded -= Ready;
        try
        {
            config = Bridge.Load();
            Format.SelectedIndex = Math.Max(0, Array.IndexOf(formats, (string?)config["outputFormat"]));
            if (Smoke)
            {
                await Task.Delay(1100);
                await Snapshot(Surface, "PAPER_TEST_IMAGE");
                if (!string.IsNullOrEmpty(Environment.GetEnvironmentVariable("PAPER_TEST_SETTINGS_IMAGE")))
                    await EditSettings();
                var response = await engine.Send(new() { ["operation"]="cacheList" });
                if (response["entries"] == null) throw new IOException("缓存接口不可用");
                Close();
                return;
            }
            try { Explorer.Ensure(); }
            catch (Exception ex) { Status.Text = "右键菜单未启用 · " + ex.Message; }
            if (args.Length == 3 && args[1] == "--translate")
            {
                SelectFile(args[2]);
                await Translate();
            }
        }
        catch (Exception ex)
        {
            if (Smoke)
            {
                File.WriteAllText(Path.Combine(Path.GetTempPath(),"pt-smoke-error.txt"),ex.ToString());
                Environment.Exit(1);
            }
            Status.Text=ex.Message;
        }
    }

    private async Task Snapshot(UIElement content, string variable)
    {
        var target = Environment.GetEnvironmentVariable(variable);
        if (string.IsNullOrEmpty(target)) return;
        var image = new RenderTargetBitmap();
        await image.RenderAsync(content);
        using var stream = File.Create(target);
        var encoder = await BitmapEncoder.CreateAsync(BitmapEncoder.PngEncoderId,stream.AsRandomAccessStream());
        encoder.SetPixelData(BitmapPixelFormat.Bgra8,BitmapAlphaMode.Premultiplied,
            (uint)image.PixelWidth,(uint)image.PixelHeight,96,96,(await image.GetPixelsAsync()).ToArray());
        await encoder.FlushAsync();
    }

    private void SelectFile(string path)
    {
        if (!File.Exists(path) || !string.Equals(Path.GetExtension(path),".pdf",StringComparison.OrdinalIgnoreCase))
            throw new IOException("请选择一个 PDF 文件。");
        file=Path.GetFullPath(path);
        FileName.Text=Path.GetFileName(file);
        ToolTipService.SetToolTip(Picker,file);
        FileHint.Text="点击更换文件";
        Status.Text="译文保存在原文件旁";
        Meter.Visibility=OpenResult.Visibility=Visibility.Collapsed;
    }
    private async Task Pick()
    {
        var picker=new FileOpenPicker();
        WinRT.Interop.InitializeWithWindow.Initialize(picker,WinRT.Interop.WindowNative.GetWindowHandle(this));
        picker.FileTypeFilter.Add(".pdf");
        var selected=await picker.PickSingleFileAsync();
        if (selected != null) SelectFile(selected.Path);
    }
    private async void Choose(object sender, RoutedEventArgs e)
    {
        try { await Pick(); } catch(Exception ex) { Status.Text=ex.Message; }
    }
    private void OnDrag(object sender, DragEventArgs e)
    {
        if (!busy && e.DataView.Contains(StandardDataFormats.StorageItems))
            e.AcceptedOperation=DataPackageOperation.Copy;
    }
    private async void OnDrop(object sender, DragEventArgs e)
    {
        try
        {
            var items=await e.DataView.GetStorageItemsAsync();
            if (items.Count!=1 || items[0] is not StorageFile pdf) throw new IOException("请一次拖入一份 PDF。");
            if (!busy) SelectFile(pdf.Path);
        }
        catch(Exception ex) { Status.Text=ex.Message; }
    }
    private void OpenFile(object sender, RoutedEventArgs e)
    {
        try { if (output!=null && File.Exists(output)) Process.Start(new ProcessStartInfo(output){UseShellExecute=true});
              else Status.Text="找不到译文，请检查原文件所在位置。"; }
        catch(Exception ex) { Status.Text=ex.Message; }
    }
    private async void RunOrStop(object sender,RoutedEventArgs e)
    {
        try
        {
            if (busy) { cancelled=true; engine.Cancel(); return; }
            if (file==null) await Pick();
            if (file!=null) await Translate();
        }
        catch(Exception ex) { Status.Text=ex.Message; }
    }

    private int Mode => (int?)config["settingsVersion"]!=2 || (bool?)config["objectLayout"]==true
        ? 2 : (bool?)config["recognition"]==true ? 1 : 0;

    private async Task Translate()
    {
        if (busy || file==null) return;
        if (new[]{"base_url","api_key","model"}.Any(k=>string.IsNullOrWhiteSpace((string?)config[k])))
            if (!await EditSettings()) return;
        busy=true; cancelled=false;
        Settings.IsEnabled=Pages.IsEnabled=Format.IsEnabled=Picker.IsEnabled=false;
        OpenResult.Visibility=Visibility.Collapsed;
        Start.Content="停止";
        Status.Text="正在准备翻译…";
        Meter.Value=0; Meter.Visibility=Visibility.Visible;
        try
        {
            var fmt=formats[Math.Max(0,Format.SelectedIndex)];
            var mode=Mode;
            config["settingsVersion"]=2; config["outputFormat"]=fmt;
            config["recognition"]=mode==1; config["objectLayout"]=mode==2;
            var request=new JsonObject { ["pdf"]=file, ["pages"]=Pages.Text.Trim(),
                ["recognition"]=mode==1, ["objectLayout"]=mode==2, ["outputFormat"]=fmt,
                ["settings"]=config.DeepClone() };
            var result=await engine.Send(request, data=>{
                Status.Text=(string?)data["stage"] ?? "翻译中…";
                if (data["percent"]!=null) Meter.Value=(double)data["percent"]!;
            });
            output=(string?)result["output"];
            if (string.IsNullOrEmpty(output)) output=(string?)result["dual"];
            if (string.IsNullOrEmpty(output)) throw new IOException("未生成译文。");
            Meter.Value=100;
            OpenResult.Visibility=Visibility.Visible;
            Status.Text="翻译完成";
            var diag=result["diagnostics"];
            if (diag?["reviewPages"] is JsonArray pages && pages.Count>0)
                Status.Text+=" · 请核对第 "+string.Join("、",pages.Take(5))+" 页";
            if ((string?)diag?["vision"]?["status"]=="unavailable") Status.Text+=" · MinerU 暂不可用";
        }
        catch(Exception ex) { Status.Text=cancelled ? "已停止" : ex.Message; Meter.Visibility=Visibility.Collapsed; }
        finally
        {
            busy=false; Start.Content="开始翻译";
            Settings.IsEnabled=Pages.IsEnabled=Format.IsEnabled=Picker.IsEnabled=true;
        }
    }
}
