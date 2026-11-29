-- Narrator - most do polskiego lektora dla gier na Unreal Engine 4/5 (UE4SS).
-- Acustic Interactive, 2026-10-28.
--
-- Co robi: podpina się pod funkcje gry związane z dialogami, napisami i dźwiękiem
-- i wysyła do Narratora nazwy obiektów/teksty z ich argumentów. Narrator sam
-- dopasowuje je do kwestii w paczce lektora (klucz dialogu z ekstrakcji albo tekst
-- napisu) i odrzuca interfejs, resztę ignoruje.
--
-- Znana gra (PROFILE): tylko sprawdzone funkcje, bez przeszukiwania obiektów.
-- Nieznana gra: wyszukiwanie po WZORCE (krótkie zamrożenie obrazu po starcie),
-- F8 w grze = ponowne wyszukanie po wczytaniu poziomu.
--
-- ROZPOZNAWANIE = true: wywołania trafiają też do UE4SS.log z prefiksem [Narrator],
-- razem z polami struktur i nazwą widgetu - stąd bierzemy profil nowej gry.
--
-- Tylko gry offline/single player. Narrator odmawia pracy przy wykrytym anty-cheacie.

local PIPE = [[\\.\pipe\narrator-engine-mod]]
local ROZPOZNAWANIE = true
local WZORCE = { "subtitle", "dialog", "conversation", "speech", "bark", "voiceline",
                 "postevent", "postakevent", "postonactor", "settext" }
local POMIJAJ = { "executeubergraph", "tick", "__delegatesignature", "onrep_", "tooltip" }
local LIMIT_LOGU_NA_FUNKCJE = 200
local MAKS_DLUGOSC = 6000
local GLEBOKOSC_STRUKTUR = 3
local PONOW_POLACZENIE_S = 2.0

-- Klasa wyróżniająca grę -> funkcje i przedrostek zdarzeń dźwiękowych z głosem.
local PROFILE = {
    {
        nazwa = "Clive Barker's Hellraiser: Revival",
        klasa = "/Script/Project.InfernoAudioSubsystem",
        glos = "^VX_",
        funkcje = {
            "/Script/Project.DialogueSubsystem:PlayLine",
            "/Script/Project.CinematicSubtitleSubsystem:WriteSubtitle",
            "/Script/Project.UIAPI:WriteSubtitle",
            "/Script/Project.UIAPI:ShowArtTextSubtitle",
            "/Script/UMG.RichTextBlock:SetText",
            "/Script/UMG.TextBlock:SetText",
            "/Script/AkAudio.AkGameplayStatics:PostEvent",
            "/Script/AkAudio.AkGameplayStatics:PostEventAtLocation",
            "/Script/AkAudio.AkGameObject:PostAkEvent",
        },
    },
}

local pipe = nil
local ostatniaProba = -100
local podpiete = {}
local licznikLogu = {}
local wzorzecGlosu = nil

local function zawiera(tekst, lista)
    for _, wzorzec in ipairs(lista) do
        if tekst:find(wzorzec, 1, true) then return true end
    end
    return false
end

local function jsonTekst(s)
    s = s:gsub('[%c"\\]', function(c)
        if c == '"' then return '\\"' end
        if c == '\\' then return '\\\\' end
        if c == '\n' then return '\\n' end
        return string.format('\\u%04x', c:byte())
    end)
    return '"' .. s .. '"'
end

local function wyslij(tekst, via)
    if pipe == nil then
        if os.clock() - ostatniaProba < PONOW_POLACZENIE_S then return end
        ostatniaProba = os.clock()
        pipe = io.open(PIPE, "wb")
        if pipe == nil then return end
        print("[Narrator] połączono z Narratorem\n")
    end
    local linia = '{"event_id":' .. jsonTekst(tekst) .. ',"text":' .. jsonTekst(tekst)
        .. ',"via":' .. jsonTekst(via) .. '}\n'
    local ok = pipe:write(linia) and pipe:flush()
    if not ok then
        pcall(function() pipe:close() end)
        pipe = nil
        print("[Narrator] Narrator rozłączony\n")
    end
end

-- Wartość prosta -> tekst: FString/FText/FName przez ToString, UObject przez nazwę.
local function opisz(wartosc)
    local typ = type(wartosc)
    if typ == "string" or typ == "number" or typ == "boolean" then return tostring(wartosc) end
    if typ ~= "userdata" then return nil end
    local okT, tekst = pcall(function() return wartosc:ToString() end)
    if okT and type(tekst) == "string" then return tekst end
    local okN, nazwa = pcall(function()
        if wartosc:IsValid() then return wartosc:GetFName():ToString() end
    end)
    if okN and type(nazwa) == "string" then return nazwa end
    return nil
end

local function strukturaPola(wlasciwosc)
    local ok, struktura = pcall(function()
        if wlasciwosc:GetClass():GetFName():ToString() ~= "StructProperty" then return nil end
        return wlasciwosc:GetStruct()
    end)
    return ok and struktura or nil
end

-- Zbiera teksty z wartości; struktury rozwija po polach, bo sama nazwa "VoLine" nic nie mówi.
local function zbierz(wartosc, wlasciwosc, sciezka, glebokosc, wynik)
    local struktura = wlasciwosc and strukturaPola(wlasciwosc)
    if struktura and glebokosc > 0 then
        pcall(function()
            struktura:ForEachProperty(function(pole)
                local nazwa = pole:GetFName():ToString()
                local okP, pod = pcall(function() return wartosc[nazwa] end)
                if okP and pod ~= nil then
                    zbierz(pod, pole, sciezka .. "." .. nazwa, glebokosc - 1, wynik)
                end
            end)
        end)
        return
    end
    local opis = opisz(wartosc)
    if opis and #opis >= 3 and #opis <= MAKS_DLUGOSC then
        table.insert(wynik, { sciezka = sciezka, tekst = opis })
    end
end

local function parametry(sciezka)
    local lista = {}
    pcall(function()
        StaticFindObject(sciezka):ForEachProperty(function(p) table.insert(lista, p) end)
    end)
    return lista
end

local function podepnij(sciezka)
    local wlasciwosci = parametry(sciezka)
    local dzwiek = sciezka:find("AkAudio", 1, true) ~= nil
    local widget = sciezka:find(":SetText", 1, true) ~= nil
    local ok, blad = pcall(function()
        RegisterHook(sciezka, function(kontekst, ...)
            local wynik = {}
            for i, param in ipairs({ ... }) do
                local okW, wartosc = pcall(function() return param:get() end)
                if not okW then wartosc = param end
                local p = wlasciwosci[i]
                local nazwa = p and p:GetFName():ToString() or tostring(i)
                zbierz(wartosc, p, nazwa, GLEBOKOSC_STRUKTUR, wynik)
            end
            local via = sciezka
            if widget then
                pcall(function() via = sciezka .. "@" .. kontekst:get():GetFullName() end)
            end
            local opisy = {}
            for _, pozycja in ipairs(wynik) do
                local liczy = not dzwiek or wzorzecGlosu == nil or pozycja.tekst:find(wzorzecGlosu) ~= nil
                if liczy then
                    wyslij(pozycja.tekst, via)
                    table.insert(opisy, pozycja.sciezka .. "=" .. pozycja.tekst)
                end
            end
            if ROZPOZNAWANIE and #opisy > 0 then
                local n = (licznikLogu[sciezka] or 0) + 1
                licznikLogu[sciezka] = n
                if n <= LIMIT_LOGU_NA_FUNKCJE then
                    print(string.format("[Narrator] WYWOŁANIE %s | %s\n", via, table.concat(opisy, " | ")))
                end
            end
        end)
    end)
    if not ok then print(string.format("[Narrator] nie podpięto %s: %s\n", sciezka, tostring(blad))) end
    return ok
end

local function znajdzProfil()
    for _, profil in ipairs(PROFILE) do
        local ok, klasa = pcall(function() return StaticFindObject(profil.klasa) end)
        if ok and klasa and klasa:IsValid() then return profil end
    end
    return nil
end

local function szukaj()
    local nowe = 0
    ForEachUObject(function(obiekt)
        local ok, pelna = pcall(function()
            if obiekt:GetClass():GetFName():ToString() ~= "Function" then return nil end
            return obiekt:GetFullName()
        end)
        if not ok or pelna == nil then return end
        local sciezka = pelna:gsub("^Function ", "")
        local male = sciezka:lower()
        if podpiete[sciezka] or not zawiera(male, WZORCE) or zawiera(male, POMIJAJ) then return end
        podpiete[sciezka] = true
        if podepnij(sciezka) then nowe = nowe + 1 end
    end)
    print(string.format("[Narrator] wyszukiwanie: %d nowych funkcji\n", nowe))
end

local function start()
    local profil = znajdzProfil()
    if profil == nil then
        szukaj()
        RegisterKeyBind(Key.F8, function() ExecuteInGameThread(szukaj) end)
        return
    end
    wzorzecGlosu = profil.glos
    local nowe = 0
    for _, sciezka in ipairs(profil.funkcje) do
        if podepnij(sciezka) then nowe = nowe + 1 end
    end
    print(string.format("[Narrator] profil %s: %d funkcji\n", profil.nazwa, nowe))
end

ExecuteWithDelay(15000, function() ExecuteInGameThread(start) end)
print("[Narrator] mod wczytany - start za 15 s\n")
