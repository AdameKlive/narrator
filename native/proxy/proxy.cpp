#include <windows.h>
#include <MinHook.h>
#include "abi.h"
#include <atomic>
#include <array>
#include <cstdio>
#include <cstring>
#include <string>

namespace {
constexpr DWORD PollMs = 10, WriteTimeoutMs = 200, StopTimeoutMs = 5000;
constexpr size_t QueueCapacity = 256, MaxIdBytes = 1024;
// Must match shared/constants.py PIPE_NAME_TEMPLATE; UTF-8 JSON + LF.
constexpr wchar_t PipePrefix[] = LR"(\\.\pipe\narrator-engine-)";
std::atomic<bool> stopping{false};
std::atomic<unsigned> status{0};
HANDLE worker = nullptr;
SRWLOCK queueLock = SRWLOCK_INIT;
struct Item { char id[MaxIdBytes]; };
std::array<Item, QueueCapacity> queue{};
size_t head = 0, count = 0;
PostEventFn postOriginal = nullptr;
StartFn startOriginal = nullptr;
PlayFn playOriginal = nullptr;
DescriptionFn getDescription = nullptr;
PathFn getPath = nullptr;
NameFn getName = nullptr;
void* targets[3]{};

void emit(const char* id) noexcept {
    if (!id || !*id || strnlen_s(id, MaxIdBytes) >= MaxIdBytes) return;
    if (!TryAcquireSRWLockExclusive(&queueLock)) return;
    if (count < QueueCapacity) {
        strcpy_s(queue[(head + count) % QueueCapacity].id, id);
        ++count;
    }
    ReleaseSRWLockExclusive(&queueLock);
}
std::uint32_t __cdecl postHook(std::uint32_t id, std::uint64_t object,
    std::uint32_t flags, AkCallback callback, void* cookie, std::uint32_t externals,
    AkExternalSourceInfo* sources, std::uint32_t playing) {
    char text[32]{};
    sprintf_s(text, "%u", id);
    emit(text);
    return postOriginal(id, object, flags, callback, cookie, externals, sources, playing);
}
int __stdcall startHook(FMOD_STUDIO_EVENTINSTANCE* instance) {
    FMOD_STUDIO_EVENTDESCRIPTION* description = nullptr;
    char id[MaxIdBytes]{};
    int required = 0;
    if (getDescription(instance, &description) == 0 && description &&
        getPath(description, id, sizeof(id), &required) == 0) emit(id);
    return startOriginal(instance);
}
int __stdcall playHook(FMOD_SYSTEM* system, FMOD_SOUND* sound,
    FMOD_CHANNELGROUP* group, int paused, FMOD_CHANNEL** channel) {
    char id[MaxIdBytes]{};
    if (getName(sound, id, sizeof(id)) == 0) emit(id);
    return playOriginal(system, sound, group, paused, channel);
}
std::wstring environment(const wchar_t* key) {
    wchar_t value[512]{};
    DWORD n = GetEnvironmentVariableW(key, value, static_cast<DWORD>(std::size(value)));
    return n && n < std::size(value) ? value : L"";
}
HMODULE module(const wchar_t* key) {
    auto name = environment(key);
    return GetModuleHandleW(name.empty() ? nullptr : name.c_str());
}
void install(unsigned index, HMODULE mod, const char* symbol, void* hook, void** original) {
    if (targets[index] || !mod || !symbol || !*symbol) return;
    auto target = reinterpret_cast<void*>(GetProcAddress(mod, symbol));
    if (!target || MH_CreateHook(target, hook, original) != MH_OK) return;
    if (MH_EnableHook(target) != MH_OK) { MH_RemoveHook(target); return; }
    targets[index] = target;
    status.fetch_or(1u << index);
}
std::string json(const char* id) {
    std::string result = "{\"event_id\": \"";
    for (const unsigned char* c = reinterpret_cast<const unsigned char*>(id); *c; ++c) {
        if (*c == '"' || *c == '\\') { result += '\\'; result += static_cast<char>(*c); }
        else if (*c < 0x20) { char escaped[7]; sprintf_s(escaped, "\\u%04x", *c); result += escaped; }
        else result += static_cast<char>(*c);
    }
    return result + "\"}\n";
}
bool write(HANDLE pipe, const std::string& message) {
    OVERLAPPED operation{};
    operation.hEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    if (!operation.hEvent) return false;
    DWORD bytes = 0;
    BOOL ok = WriteFile(pipe, message.data(), static_cast<DWORD>(message.size()), &bytes, &operation);
    if (!ok && GetLastError() == ERROR_IO_PENDING) {
        if (WaitForSingleObject(operation.hEvent, WriteTimeoutMs) != WAIT_OBJECT_0) {
            CancelIoEx(pipe, &operation);
        }
        ok = GetOverlappedResult(pipe, &operation, &bytes, TRUE);
    }
    CloseHandle(operation.hEvent);
    return ok && bytes == message.size();
}
DWORD WINAPI run(void*) {
    // Keep detours/code alive for process lifetime; hot unloading is unsupported.
    HMODULE pinned = nullptr;
    GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_PIN,
        reinterpret_cast<LPCWSTR>(&run), &pinned);
    auto game = environment(L"NARRATOR_GAME_ID");
    if (game.empty() || game.find_first_not_of(L"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != std::wstring::npos)
        return 0;
    if (MH_Initialize() != MH_OK) return 0;
    auto pipeName = std::wstring(PipePrefix) + game;
    auto symbolWide = environment(L"NARRATOR_WWISE_EXPORT");
    std::string symbol;
    for (wchar_t c : symbolWide) {
        if (c > 127) return 0;
        symbol += static_cast<char>(c);
    }
    HANDLE pipe = INVALID_HANDLE_VALUE;
    while (!stopping.load()) {
        install(0, module(L"NARRATOR_WWISE_MODULE"), symbol.c_str(), reinterpret_cast<void*>(&postHook), reinterpret_cast<void**>(&postOriginal));
        auto studio = module(L"NARRATOR_FMOD_STUDIO_MODULE");
        if (!(status.load() & 2) && studio) {
            getDescription = reinterpret_cast<DescriptionFn>(GetProcAddress(studio, "FMOD_Studio_EventInstance_GetDescription"));
            getPath = reinterpret_cast<PathFn>(GetProcAddress(studio, "FMOD_Studio_EventDescription_GetPath"));
            if (getDescription && getPath) install(1, studio, "FMOD_Studio_EventInstance_Start", reinterpret_cast<void*>(&startHook), reinterpret_cast<void**>(&startOriginal));
        }
        auto core = module(L"NARRATOR_FMOD_CORE_MODULE");
        if (!(status.load() & 4) && core) {
            getName = reinterpret_cast<NameFn>(GetProcAddress(core, "FMOD_Sound_GetName"));
            if (getName) install(2, core, "FMOD_System_PlaySound", reinterpret_cast<void*>(&playHook), reinterpret_cast<void**>(&playOriginal));
        }
        if (pipe == INVALID_HANDLE_VALUE) {
            pipe = CreateFileW(pipeName.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr);
        }
        Item item{};
        bool have = false;
        AcquireSRWLockExclusive(&queueLock);
        if (count) { item = queue[head]; head = (head + 1) % QueueCapacity; --count; have = true; }
        ReleaseSRWLockExclusive(&queueLock);
        // Best effort: no replay of stale speech while Runtime is absent.
        if (have && pipe != INVALID_HANDLE_VALUE && !write(pipe, json(item.id))) {
            CloseHandle(pipe); pipe = INVALID_HANDLE_VALUE;
        }
        Sleep(PollMs);
    }
    if (pipe != INVALID_HANDLE_VALUE) CloseHandle(pipe);
    // Caller must quiesce all audio calls before NarratorStop.
    for (auto target : targets) if (target) { MH_DisableHook(target); MH_RemoveHook(target); }
    MH_Uninitialize();
    status.store(0);
    return 0;
}
}
extern "C" __declspec(dllexport) unsigned NarratorStatus() { return status.load(); }
extern "C" __declspec(dllexport) BOOL NarratorStop() {
    stopping.store(true);
    if (!worker) return TRUE;
    if (WaitForSingleObject(worker, StopTimeoutMs) != WAIT_OBJECT_0) return FALSE;
    CloseHandle(worker); worker = nullptr;
    return TRUE;
}
BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(instance);
        worker = CreateThread(nullptr, 0, run, nullptr, 0, nullptr);
    }
    // Never wait or remove hooks under the loader lock.
    return TRUE;
}
