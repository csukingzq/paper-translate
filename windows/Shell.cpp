// A small out-of-process Explorer command. No Python or WinUI in the shell.
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <shobjidl.h>
#include <shlwapi.h>
#include <wrl.h>
#include <string>

using namespace Microsoft::WRL;
static const GUID CommandId = {0xd3521913,0x4e3b,0x47d9,{0xa8,0x6b,0x2c,0x90,0xcc,0x03,0xbf,0xa4}};

static HRESULT ApplicationPath(std::wstring& file) {
    DWORD enabled=0, size=sizeof(enabled);
    constexpr auto root=L"Software\\PaperTranslate";
    if (RegGetValueW(HKEY_CURRENT_USER,root,L"ExplorerMenu",RRF_RT_REG_DWORD,nullptr,&enabled,&size) || !enabled)
        return E_ACCESSDENIED;
    wchar_t buffer[32768]{};
    size=sizeof(buffer);
    if (RegGetValueW(HKEY_CURRENT_USER,root,L"Executable",RRF_RT_REG_SZ,nullptr,buffer,&size)
        || _wcsicmp(PathFindFileNameW(buffer),L"Paper Translate.exe") || PathIsRelativeW(buffer)
        || !PathFileExistsW(buffer)) return HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND);
    file=buffer;
    return S_OK;
}

static HRESULT Launch(const std::wstring& file, PCWSTR pdf) {
    std::wstring cmd=L"\""+file+L"\"";
    if(pdf) cmd+=std::wstring(L" --translate \"")+pdf+L"\"";
    STARTUPINFOW si{sizeof(si)};
    PROCESS_INFORMATION pi{};
    if(!CreateProcessW(file.c_str(),cmd.data(),nullptr,nullptr,FALSE,0,nullptr,nullptr,&si,&pi))
        return HRESULT_FROM_WIN32(GetLastError());
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return S_OK;
}

#ifdef LAUNCHER
int WINAPI wWinMain(HINSTANCE,HINSTANCE,PWSTR,int) {
    std::wstring file;
    return SUCCEEDED(ApplicationPath(file)) && SUCCEEDED(Launch(file,nullptr)) ? 0 : 1;
}
#else
static HRESULT Selection(IShellItemArray* selection, std::wstring& path) {
    DWORD count=0;
    ComPtr<IShellItem> item;
    if(!selection || FAILED(selection->GetCount(&count)) || count!=1 ||
       FAILED(selection->GetItemAt(0,&item))) return E_INVALIDARG;
    PWSTR name=nullptr;
    HRESULT hr=item->GetDisplayName(SIGDN_FILESYSPATH,&name);
    if(FAILED(hr)) return hr;
    path=name;
    CoTaskMemFree(name);
    if(_wcsicmp(PathFindExtensionW(path.c_str()),L".pdf") ||
        PathIsDirectoryW(path.c_str())) return E_INVALIDARG;
    return S_OK;
}

class __declspec(uuid("D3521913-4E3B-47D9-A86B-2C90CC03BFA4")) TranslateCommand final :
    public RuntimeClass<RuntimeClassFlags<ClassicCom>,IExplorerCommand> {
public:
    IFACEMETHODIMP GetTitle(IShellItemArray*,PWSTR* title) override {
        return SHStrDupW(L"翻译 PDF",title);
    }
    IFACEMETHODIMP GetIcon(IShellItemArray*,PWSTR* icon) override {
        std::wstring file; HRESULT hr=ApplicationPath(file);
        return FAILED(hr)?hr:SHStrDupW((file+L",0").c_str(),icon);
    }
    IFACEMETHODIMP GetToolTip(IShellItemArray*,PWSTR* tip) override {
        return SHStrDupW(L"按当前设置翻译并保存在原文件旁",tip);
    }
    IFACEMETHODIMP GetCanonicalName(GUID* id) override { *id=CommandId;return S_OK; }
    IFACEMETHODIMP GetState(IShellItemArray* items,BOOL slow,EXPCMDSTATE* state) override {
        *state=ECS_HIDDEN;
        if(!slow) return E_PENDING;
        std::wstring file,path;
        if(SUCCEEDED(Selection(items,path)) && SUCCEEDED(ApplicationPath(file))) *state=ECS_ENABLED;
        return S_OK;
    }
    IFACEMETHODIMP Invoke(IShellItemArray* items,IBindCtx*) override {
        std::wstring file,path;
        HRESULT hr=Selection(items,path);
        if(FAILED(hr)) return hr;
        hr=ApplicationPath(file);
        return FAILED(hr)?hr:Launch(file,path.c_str());
    }
    IFACEMETHODIMP GetFlags(EXPCMDFLAGS* flags) override { *flags=ECF_DEFAULT;return S_OK; }
    IFACEMETHODIMP EnumSubCommands(IEnumExplorerCommand** items) override { *items=nullptr;return E_NOTIMPL; }
};
CoCreatableClass(TranslateCommand);
#pragma comment(linker, "/export:DllGetClassObject,PRIVATE")
#pragma comment(linker, "/export:DllCanUnloadNow,PRIVATE")
STDAPI DllGetClassObject(REFCLSID id,REFIID iid,void** result) {
    return Module<InProc>::GetModule().GetClassObject(id,iid,result);
}
STDAPI DllCanUnloadNow() {
    return Module<InProc>::GetModule().Terminate()?S_OK:S_FALSE;
}
#endif
