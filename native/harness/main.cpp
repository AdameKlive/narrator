#include <windows.h>
#include "../proxy/abi.h"
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
extern "C" __declspec(dllimport) unsigned NarratorStatus();
extern "C" __declspec(dllimport) BOOL NarratorStop();
struct FMOD_STUDIO_EVENTINSTANCE { const char* path; };
struct FMOD_STUDIO_EVENTDESCRIPTION { const char* path; };
struct FMOD_SOUND { const char* name; };
static unsigned posts = 0, starts = 0, plays = 0;
static bool argumentsOk = true;
static constexpr DWORD ReadyTimeoutMs = 5000;
extern "C" __declspec(dllexport) __declspec(noinline)
std::uint32_t __cdecl HarnessPostEvent(std::uint32_t id, std::uint64_t object,
    std::uint32_t flags, AkCallback callback, void* cookie, std::uint32_t externals,
    AkExternalSourceInfo* sources, std::uint32_t playing) {
    ++posts;
    argumentsOk &= object == 0x123456789abcdef0ULL && flags == 17 && !callback &&
        cookie == &posts && externals == 0 && !sources && playing == 91;
    return id + playing;
}
extern "C" __declspec(dllexport) __declspec(noinline)
int __stdcall FMOD_Studio_EventInstance_Start(FMOD_STUDIO_EVENTINSTANCE* instance) {
    ++starts; argumentsOk &= instance && instance->path; return 23;
}
extern "C" __declspec(dllexport) int __stdcall FMOD_Studio_EventInstance_GetDescription(
    FMOD_STUDIO_EVENTINSTANCE* instance, FMOD_STUDIO_EVENTDESCRIPTION** description) {
    // Separate object rather than interpreting opaque handles as an event ID.
    static FMOD_STUDIO_EVENTDESCRIPTION value{};
    value.path = instance->path; *description = &value; return 0;
}
extern "C" __declspec(dllexport) int __stdcall FMOD_Studio_EventDescription_GetPath(
    FMOD_STUDIO_EVENTDESCRIPTION* description, char* path, int size, int* required) {
    *required = static_cast<int>(strlen(description->path) + 1);
    return strcpy_s(path, size, description->path) == 0 ? 0 : 1;
}
extern "C" __declspec(dllexport) __declspec(noinline)
int __stdcall FMOD_System_PlaySound(FMOD_SYSTEM* system, FMOD_SOUND* sound,
    FMOD_CHANNELGROUP* group, int paused, FMOD_CHANNEL** channel) {
    ++plays;
    argumentsOk &= system == reinterpret_cast<FMOD_SYSTEM*>(&plays) && sound && !group && paused == 1 && channel;
    *channel = reinterpret_cast<FMOD_CHANNEL*>(sound);
    return 29;
}
extern "C" __declspec(dllexport) int __stdcall FMOD_Sound_GetName(FMOD_SOUND* sound, char* name, int size) {
    return strcpy_s(name, size, sound->name) == 0 ? 0 : 1;
}
bool forwarding() {
    HMODULE proxy = GetModuleHandleW(L"version.dll");
    wchar_t actual[MAX_PATH]{}, exe[MAX_PATH]{}, system[MAX_PATH]{};
    GetModuleFileNameW(proxy, actual, MAX_PATH);
    GetModuleFileNameW(nullptr, exe, MAX_PATH);
    std::wstring expected(exe); expected.resize(expected.find_last_of(L'\\') + 1); expected += L"version.dll";
    if (_wcsicmp(actual, expected.c_str())) return false;
    GetSystemDirectoryW(system, MAX_PATH); wcscat_s(system, L"\\version.dll");
    HMODULE original = LoadLibraryW(system);
    const char* names[] = {"GetFileVersionInfoA","GetFileVersionInfoByHandle","GetFileVersionInfoExA","GetFileVersionInfoExW","GetFileVersionInfoSizeA","GetFileVersionInfoSizeExA","GetFileVersionInfoSizeExW","GetFileVersionInfoSizeW","GetFileVersionInfoW","VerFindFileA","VerFindFileW","VerInstallFileA","VerInstallFileW","VerLanguageNameA","VerLanguageNameW","VerQueryValueA","VerQueryValueW"};
    for (unsigned i = 0; i < 17; ++i)
        if (!GetProcAddress(proxy, names[i]) || GetProcAddress(proxy, names[i]) != GetProcAddress(proxy, MAKEINTRESOURCEA(i+1))) return false;
    using Size = DWORD (WINAPI*)(LPCWSTR, LPDWORD);
    DWORD ignored = 0;
    DWORD size = reinterpret_cast<Size>(GetProcAddress(proxy,"GetFileVersionInfoSizeW"))(system,&ignored);
    if (!size || size != reinterpret_cast<Size>(GetProcAddress(original,"GetFileVersionInfoSizeW"))(system,&ignored)) return false;
    using Info = BOOL (WINAPI*)(LPCWSTR,DWORD,DWORD,LPVOID);
    std::vector<char> a(size), b(size);
    if (!reinterpret_cast<Info>(GetProcAddress(proxy,"GetFileVersionInfoW"))(system,0,size,a.data()) ||
        !reinterpret_cast<Info>(GetProcAddress(original,"GetFileVersionInfoW"))(system,0,size,b.data()) || a != b) return false;
    using Query = BOOL (WINAPI*)(LPCVOID,LPCWSTR,LPVOID*,PUINT);
    void* data = nullptr; UINT bytes = 0;
    if (!reinterpret_cast<Query>(GetProcAddress(proxy,"VerQueryValueW"))(a.data(),L"\\",&data,&bytes) || !bytes) return false;
    // Fifth argument is on the stack: exercise forwarding beyond register arguments.
    using InfoEx = BOOL (WINAPI*)(DWORD,LPCWSTR,DWORD,DWORD,LPVOID);
    if (!reinterpret_cast<InfoEx>(GetProcAddress(proxy,"GetFileVersionInfoExW"))(FILE_VER_GET_NEUTRAL,system,0,size,a.data()) ||
        !reinterpret_cast<InfoEx>(GetProcAddress(original,"GetFileVersionInfoExW"))(FILE_VER_GET_NEUTRAL,system,0,size,b.data()) || a != b) return false;
    FreeLibrary(original);
    return true;
}
int main() {
    if (!forwarding()) { puts("Forwarding failed"); return 1; }
    const auto deadline = GetTickCount64() + ReadyTimeoutMs;
    while (NarratorStatus() != 7 && GetTickCount64() < deadline) Sleep(10);
    if (NarratorStatus() != 7) { puts("Hooks not ready"); NarratorStop(); return 2; }
    for (std::uint32_t id : {4471u, 9002u, 4294967295u})
        argumentsOk &= HarnessPostEvent(id,0x123456789abcdef0ULL,17,nullptr,&posts,0,nullptr,91) == id + 91;
    for (const char* path : {"event:/dialog/hello", "event:/dialog/quote\"\\\n"}) {
        FMOD_STUDIO_EVENTINSTANCE instance{path};
        argumentsOk &= FMOD_Studio_EventInstance_Start(&instance) == 23;
    }
    for (const char* name : {"voice_001.wav", "voice_002.wav"}) {
        FMOD_SOUND sound{name}; FMOD_CHANNEL* channel = nullptr;
        argumentsOk &= FMOD_System_PlaySound(reinterpret_cast<FMOD_SYSTEM*>(&plays),&sound,nullptr,1,&channel) == 29;
        argumentsOk &= channel == reinterpret_cast<FMOD_CHANNEL*>(&sound);
    }
    // Python acknowledges only after EnginePipeSource yields all expected LineHit.
    puts("CALLS_DONE"); fflush(stdout);
    getchar();
    bool stopped = NarratorStop() != FALSE;
    if (!argumentsOk || posts != 3 || starts != 2 || plays != 2 || !stopped) return 3;
    puts("PASS: side-loading, forwarding, 3 detours, original arguments/results, shutdown");
    return 0;
}
