# Naprawa fasady UnityEngine

Narzędzie .NET 8 korzysta wyłącznie z lokalnych DLL AsmResolver (bez NuGet).
Domyślnie szuka ich w `D:\ClaudeCode\narrator_tools\il2cppinterop`;
inną lokalizację można podać przez `-p:AsmResolverDir=...`.
Lokalny `NuGet.Config` usuwa wszystkie źródła pakietów.

Z katalogu głównego repo:

```powershell
dotnet run --project native/bepinex_plugin/tools/TypeForwardFix -- native/bepinex_plugin/references/Managed
```

Opcjonalnie po katalogu podaj nazwy typów z przestrzeni `UnityEngine`, np.
`MonoBehaviour Component`. Dodawaj tylko typy wymagane przez diagnostykę.
Narzędzie sprawdza definicję w CoreModule, pobiera jego tożsamość z manifestu,
odrzuca sprzeczne istniejące eksporty i weryfikuje zapis przed podmianą pliku.
Pierwszy zapis zachowuje oryginał jako `UnityEngine.dll.before-typeforward.bak`.
Powtórne uruchomienie nie zmienia poprawionej fasady.

Weryfikacja kompilacji bez sieci (pakiet NETStandard.Library musi być w cache):

```powershell
dotnet build native/bepinex_plugin/Narrator.Subtitles.csproj -v:normal -p:RestoreSources=D:/Narrator/native/bepinex_plugin/tools/TypeForwardFix -p:NuGetAudit=false
```

Wynik 2026-09-08: forwarder naprawiony, ale build nadal wymaga brakującego
`Il2CppInterop.Runtime` z typem `Il2CppObjectBase`. To narzędzie nie zastępuje
runtime ani nie potwierdza zgodności BepInEx 5 z wygenerowanymi wrapperami IL2CPP.
