// Exercise the actual IExplorerCommand using a shell-created selection.
#include <windows.h>
#include <shobjidl.h>
#include <shlobj.h>
#include <wrl.h>
#include <stdio.h>
using Microsoft::WRL::ComPtr;
static constexpr GUID id={0xd3521913,0x4e3b,0x47d9,{0xa8,0x6b,0x2c,0x90,0xcc,0x03,0xbf,0xa4}};
#define CHECK(call) do { HRESULT hr=(call); if(FAILED(hr)) {printf("line %d: %08x\n",__LINE__,(unsigned)hr);return 1;} } while(0)
int wmain(int argc,wchar_t** argv) {
    if(argc!=3) return 2;
    CHECK(CoInitializeEx(nullptr,COINIT_APARTMENTTHREADED));
    ComPtr<IExplorerCommand> command;
    if(wcscmp(argv[1],L"--registered")==0) {
        CHECK(CoCreateInstance(id,nullptr,CLSCTX_LOCAL_SERVER,IID_PPV_ARGS(&command)));
    } else {
        auto lib=LoadLibraryW(argv[1]);
        if(!lib) return 3;
        auto factoryFn=reinterpret_cast<HRESULT(WINAPI*)(REFCLSID,REFIID,void**)>(GetProcAddress(lib,"DllGetClassObject"));
        if(!factoryFn) return 4;
        ComPtr<IClassFactory> factory;
        CHECK(factoryFn(id,IID_PPV_ARGS(&factory)));
        CHECK(factory->CreateInstance(nullptr,IID_PPV_ARGS(&command)));
    }
    ComPtr<IShellItem> file;
    CHECK(SHCreateItemFromParsingName(argv[2],nullptr,IID_PPV_ARGS(&file)));
    ComPtr<IShellItemArray> selection;
    CHECK(SHCreateShellItemArrayFromShellItem(file.Get(),IID_PPV_ARGS(&selection)));
    EXPCMDSTATE state{};
    CHECK(command->GetState(selection.Get(),TRUE,&state));
    if (state!=ECS_ENABLED) return 5;
    PWSTR title=nullptr;
    CHECK(command->GetTitle(selection.Get(),&title));
    if(!title || wcscmp(title,L"翻译 PDF")) return 6;
    CoTaskMemFree(title);
    CHECK(command->Invoke(selection.Get(),nullptr));
    printf("Explorer command invoked.\n");
    return 0;
}
