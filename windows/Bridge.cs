using System.Diagnostics;
using System.Text;
using System.Text.Json.Nodes;

namespace PaperTranslate;

internal sealed class Bridge
{
    public static readonly string Root = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, ".."));
    public static readonly string Home = Environment.GetEnvironmentVariable("PAPER_TRANSLATE_HOME")
        ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Paper Translate");
    public static JsonObject Load()
    {
        var file = Path.Combine(Home, "config.json");
        return File.Exists(file) ? JsonNode.Parse(File.ReadAllText(file))!.AsObject() : new();
    }

    private Process? process;
    public void Cancel()
    {
        try { if (process is { HasExited: false }) process.Kill(true); }
        catch (InvalidOperationException) { }
    }

    public async Task<JsonObject> Send(JsonObject request, Action<JsonObject>? progress = null)
    {
        var info = new ProcessStartInfo(Path.Combine(Root, "python", "python.exe"))
        {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Root,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardInputEncoding = new UTF8Encoding(false),
            ArgumentList = { "-I", "-B", "-X", "utf8", "-u", Path.Combine(Root, "runtime.py") }
        };
        info.Environment["PYTHONUTF8"] = "1";
        info.Environment["PYTHONIOENCODING"] = "utf-8";
        using var child = Process.Start(info) ?? throw new IOException("无法启动翻译引擎。");
        process = child;
        try
        {
            var drain = child.StandardError.BaseStream.CopyToAsync(Stream.Null);
            await child.StandardInput.WriteAsync(request.ToJsonString());
            child.StandardInput.Close();
            JsonObject? result = null;
            string? error = null;
            while (await child.StandardOutput.ReadLineAsync() is string line)
            {
                if (!line.StartsWith('{')) continue;
                JsonObject row;
                try { row = JsonNode.Parse(line)!.AsObject(); }
                catch (System.Text.Json.JsonException) { continue; }
                switch ((string?)row["type"])
                {
                    case "progress": progress?.Invoke(row["value"]!.AsObject()); break;
                    case "error": error = (string?)row["error"]; break;
                    case "result": result = row["value"]!.AsObject(); break;
                    default: result = row; break;
                }
            }
            await child.WaitForExitAsync();
            await drain;
            if (error != null || child.ExitCode != 0) throw new IOException(error ?? "引擎未完成任务，请检查网络和可用空间。");
            return result ?? new();
        }
        finally { process = null; }
    }
}
