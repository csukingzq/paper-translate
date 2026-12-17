using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json.Nodes;

namespace PaperTranslate;

public sealed partial class MainWindow
{
    private async void Configure(object sender, RoutedEventArgs e)
    {
        try { await EditSettings(); } catch(Exception ex) { Status.Text=ex.Message; }
    }
    private async Task<bool> EditSettings()
    {
        var engineChoice=new ComboBox { Header="翻译引擎", ItemsSource=new[] {
            "PDF2zh","扫描件 · MinerU","公式保护与原位翻译" }, SelectedIndex=Mode,
            HorizontalAlignment=HorizontalAlignment.Stretch };
        var address=new TextBox { Header="接口地址", Text=(string?)config["base_url"] ?? "https://api.deepseek.com/v1" };
        var model=new TextBox { Header="模型名称", Text=(string?)config["model"] ?? "" };
        var secret=new PasswordBox { Header="API 密钥", Password=(string?)config["api_key"] ?? "" };
        var menu=new CheckBox { Content="在 PDF 右键菜单中显示「翻译 PDF」", IsThreeState=false, IsChecked=Explorer.Enabled };
        var note=new TextBlock { Text=Explorer.Status(), FontSize=12, Opacity=.76, TextWrapping=TextWrapping.Wrap };
        var modern=new Button { Content="启用一级菜单（需要管理员确认）", Visibility=Explorer.ModernAvailable? Visibility.Visible:Visibility.Collapsed };
        var cache=new Button { Content="文档缓存" };
        var error=new TextBlock { TextWrapping=TextWrapping.Wrap, Visibility=Visibility.Collapsed };
        var system=new StackPanel { Spacing=6, Padding=new Thickness(4), Children={menu,note,modern} };
        var panel=new StackPanel { Spacing=14, MinWidth=300, Children={system,engineChoice,address,model,secret,cache,error} };
        var dialog=new ContentDialog { Title="设置", XamlRoot=Surface.XamlRoot, Content=new ScrollViewer { Content=panel, MaxHeight=Math.Max(150,Surface.ActualHeight-180) },
            PrimaryButtonText="保存", CloseButtonText="关闭", DefaultButton=ContentDialogButton.Primary };
        bool showCache=false;
        cache.Click+=(_,_)=>{ showCache=true; dialog.Hide(); };
        // Shell integration is a per-user preference, independent of API validation.
        bool changing=false;
        void Toggle(object source,RoutedEventArgs ev)
        {
            if(changing) return;
            changing=true;
            try
            {
                Explorer.Set(menu.IsChecked==true);
                note.Text=Explorer.Status();
            }
            catch(Exception ex) { note.Text=ex.Message; }
            menu.IsChecked=Explorer.Enabled;
            modern.IsEnabled=Explorer.Enabled;
            changing=false;
        }
        menu.Checked+=Toggle;
        menu.Unchecked+=Toggle;
        modern.IsEnabled=Explorer.Enabled;
        modern.Click+=async (_,_)=>{
            modern.IsEnabled=false;
            try
            {
                note.Text="正在安装未签名的资源管理器扩展，可在系统提示中取消。";
                note.Text=await Explorer.InstallModern();
            }
            catch (System.ComponentModel.Win32Exception ex) when (ex.NativeErrorCode==1223)
            { note.Text=Explorer.Status(); }
            catch(Exception ex) { note.Text=ex.Message; }
            finally { modern.IsEnabled=true; }
        };
        dialog.PrimaryButtonClick+=async (_,args)=>{
            var deferral=args.GetDeferral();
            try
            {
                var next=new JsonObject { ["settingsVersion"]=2,["base_url"]=address.Text.Trim(),
                    ["model"]=model.Text.Trim(),["api_key"]=secret.Password.Trim(),
                    ["objectLayout"]=engineChoice.SelectedIndex==2,["recognition"]=engineChoice.SelectedIndex==1,
                    ["outputFormat"]=formats[Math.Max(0,Format.SelectedIndex)] };
                await engine.Send(new(){["operation"]="save",["settings"]=next.DeepClone()});
                config=next;
            }
            catch(Exception ex) { args.Cancel=true;error.Visibility=Visibility.Visible;error.Text=ex.Message; }
            finally { deferral.Complete(); }
        };
        if (Smoke)
        {
            // An isolated empty profile is used by the CI window test.
            address.Text=""; secret.Password=""; model.Text="";
            var showing=dialog.ShowAsync();
            await Task.Delay(700);
            if (Environment.GetEnvironmentVariable("GITHUB_ACTIONS")=="true" && Explorer.Enabled)
            {
                menu.IsChecked=false;
                if (Explorer.Enabled) throw new IOException("菜单未关闭");
                Explorer.Ensure();
                if (Explorer.Enabled) throw new IOException("未保留关闭设置");
                menu.IsChecked=true;
                if (!Explorer.Enabled) throw new IOException("菜单未启用");
                await Task.Delay(350);
            }
            await Snapshot(system,"PAPER_TEST_SETTINGS_IMAGE");
            dialog.Hide();
            await showing;
            return false;
        }
        var saved=await dialog.ShowAsync()==ContentDialogResult.Primary;
        if (showCache) await ShowCache();
        return saved;
    }
    private async Task ShowCache()
    {
        var rows=(await engine.Send(new(){["operation"]="cacheList"}))["entries"]!.AsArray();
        var list=new ListView {MaxHeight=280, MinWidth=280};
        foreach(var r in rows)
            list.Items.Add($"{r!["name"]}   {(double)r["bytes"]!/1048576:F1} MB");
        var dlg=new ContentDialog { XamlRoot=Surface.XamlRoot,Title="文档缓存",
            Content=rows.Count>0 ? list : "暂无缓存",CloseButtonText="关闭",
            PrimaryButtonText="清理选中项",IsPrimaryButtonEnabled=false };
        list.SelectionChanged+=(_,_)=>dlg.IsPrimaryButtonEnabled=list.SelectedIndex>=0;
        if (await dlg.ShowAsync()!=ContentDialogResult.Primary) return;
        var confirm=new ContentDialog { XamlRoot=Surface.XamlRoot, Title="清理这份文档的缓存？",
            Content="下次翻译可能需要重新调用翻译接口。", PrimaryButtonText="清理",CloseButtonText="取消" };
        if (await confirm.ShowAsync()==ContentDialogResult.Primary)
            await engine.Send(new(){["operation"]="cacheClear",["identity"]=(string?)rows[list.SelectedIndex]!["id"]});
    }
}
