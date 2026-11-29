#include <windows.h>
#include <iterator>
// Resolve lazily outside DllMain; System32 absolute path prevents recursive loading.
extern "C" void* ResolveVersion(unsigned index) {
    static HMODULE original = [] {
        wchar_t path[MAX_PATH]{};
        const UINT length = GetSystemDirectoryW(path, MAX_PATH);
        if (!length || length + 13 >= MAX_PATH) return HMODULE{};
        wcscat_s(path, L"\\version.dll");
        return LoadLibraryW(path);
    }();
    static const char* names[] = {"GetFileVersionInfoA","GetFileVersionInfoByHandle","GetFileVersionInfoExA","GetFileVersionInfoExW","GetFileVersionInfoSizeA","GetFileVersionInfoSizeExA","GetFileVersionInfoSizeExW","GetFileVersionInfoSizeW","GetFileVersionInfoW","VerFindFileA","VerFindFileW","VerInstallFileA","VerInstallFileW","VerLanguageNameA","VerLanguageNameW","VerQueryValueA","VerQueryValueW"};
    auto address = original && index < std::size(names) ? GetProcAddress(original, names[index]) : nullptr;
    if (!address) RaiseFailFastException(nullptr, nullptr, 0);
    return reinterpret_cast<void*>(address);
}
