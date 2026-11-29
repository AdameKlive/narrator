#pragma once
#include <cstdint>
// Windows x64 ABI, Wwise 2024.1 numeric PostEvent overload; opaque SDK objects.
struct AkCallbackInfo;
struct AkExternalSourceInfo;
using AkCallback = void (__cdecl*)(int, AkCallbackInfo*);
using PostEventFn = std::uint32_t (__cdecl*)(std::uint32_t, std::uint64_t,
    std::uint32_t, AkCallback, void*, std::uint32_t, AkExternalSourceInfo*, std::uint32_t);
struct FMOD_STUDIO_EVENTINSTANCE;
struct FMOD_STUDIO_EVENTDESCRIPTION;
struct FMOD_SYSTEM;
struct FMOD_SOUND;
struct FMOD_CHANNELGROUP;
struct FMOD_CHANNEL;
using StartFn = int (__stdcall*)(FMOD_STUDIO_EVENTINSTANCE*);
using PlayFn = int (__stdcall*)(FMOD_SYSTEM*, FMOD_SOUND*, FMOD_CHANNELGROUP*, int, FMOD_CHANNEL**);
using DescriptionFn = int (__stdcall*)(FMOD_STUDIO_EVENTINSTANCE*, FMOD_STUDIO_EVENTDESCRIPTION**);
using PathFn = int (__stdcall*)(FMOD_STUDIO_EVENTDESCRIPTION*, char*, int, int*);
using NameFn = int (__stdcall*)(FMOD_SOUND*, char*, int);
