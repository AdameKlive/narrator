> Aktualizacja M2: decyzją właściciela walidację sprzętową odłożono na koniec. Dawne stwierdzenia o wstrzymaniu M2 poniżej są historyczne; aktualny status i wspólna lista zadań: [M2_REPORT.md](M2_REPORT.md).

# M1 - pomiar offline, 2026-09-06

Implementacja offline gotowa do przeglądu. Formalne kryterium wyjścia M1 niepotwierdzone.
Nie rozpoczęto M2.

## Odtworzenie

```powershell
python -m studio.fingerprint tests/fixtures/audio --db artifacts/lines.db
python -m studio.fingerprint.measure --db artifacts/lines.db --sample tests/fixtures/audio
python -m studio.fingerprint.measure --db artifacts/lines.db --recording sciezka/do/rozgrywki.wav
python -m pytest -q
```

Katalog `artifacts` należy wcześniej utworzyć. CLI nagrania zwraca surowe trafienia
z czasem końca okna (1,5 s, krok 100 ms), bez deduplikacji zdarzeń.

## Metoda i wyniki

24 klipy Marcusa, 0,441-11,389 s, w tym cztery poniżej 0,7 s.
Lista plików: `tests/fixtures/audio/README.md`. Indeks: 74 904 landmarki z maksymalnie
pierwszych 2 s każdego klipu. Długość oryginału zapisana w bazie jest pełna.
Zapytania to początki tych samych klipów, ograniczone do podanego czasu.
Dla krótszych plików używany jest cały dostępny sygnał, bez sztucznego wydłużania.
Szum Gaussa dodawany według RMS sygnału, seed i parametry z `MEASUREMENT_*`.
Każdy wiersz obejmuje 24 próby pozytywne i 24 negatywne (sam szum).

| Limit sygnału (ms) | SNR (dB) | Trafienia | Hit-rate | Błędna linia | FP na szumie |
|---:|---:|---:|---:|---:|---:|
| 200 | czysty | 20/24 | 83.33% | 0 | 0/24 |
| 200 | 20 | 20/24 | 83.33% | 0 | 0/24 |
| 200 | 10 | 7/24 | 29.17% | 0 | 0/24 |
| 200 | 0 | 0/24 | 0.00% | 0 | 0/24 |
| 400 | czysty | 24/24 | 100.00% | 0 | 0/24 |
| 400 | 20 | 24/24 | 100.00% | 0 | 0/24 |
| 400 | 10 | 10/24 | 41.67% | 0 | 0/24 |
| 400 | 0 | 0/24 | 0.00% | 0 | 0/24 |
| 700 | czysty | 24/24 | 100.00% | 0 | 0/24 |
| 700 | 20 | 24/24 | 100.00% | 0 | 0/24 |
| 700 | 10 | 11/24 | 45.83% | 0 | 0/24 |
| 700 | 0 | 0/24 | 0.00% | 0 | 0/24 |
| 1500 | czysty | 24/24 | 100.00% | 0 | 0/24 |
| 1500 | 20 | 24/24 | 100.00% | 0 | 0/24 |
| 1500 | 10 | 8/24 | 33.33% | 0 | 0/24 |
| 1500 | 0 | 0/24 | 0.00% | 0 | 0/24 |

Łącznie: zero błędnych wskazań linii w 384 próbach pozytywnych i zero trafień
w 384 próbach samego szumu (obserwowany FP 0%). Nie jest to oszacowanie FP dla gry.

Pierwotny matcher przepuszczał szum: dla 400 ms 15/24 negatywów przy czystej
serii pomiarowej. Dodano minimalną proporcję zgodnych landmarków 0,03, pozostawiając
istniejące hashowanie i głosowanie po offsecie. Próg dobrano na tej próbce;
wyniki nie są niezależną walidacją. Ograniczenie FP pogorszyło czułość na silny szum.

Najkrótszy badany limit z >=95% trafień to 400 ms dla czystego sygnału i 20 dB.
Przy 10 dB i 0 dB żaden badany limit nie osiąga celu. Nie sprawdzono muzyki,
efektów, DSP gry ani nieznanych dialogów; szum Gaussa ich nie zastępuje.

## Checkpointy i ograniczenia

Każde 20 zmienionych klipów: wspólny commit danych i znacznika ukończenia.
Wznowienie pomija pliki o niezmienionym SHA-256 i wersji algorytmu, również ciszę.
Zmiana pliku zastępuje odciski, zachowując ID i istniejące teksty linii.
`voice_ref` jest pełną ścieżką: przeniesienie katalogu tworzy nowe referencje.
Usuwanie klipów z dysku nie usuwa automatycznie ich linii z bazy.

Testy obejmują checkpoint po przerwaniu, idempotencję, zmianę audio, resampling
stereo, metadane, offset, progi krótkich klipów, remisy, duplikaty i ciszę.
Próbka gry pozostaje poza Gitem; bez niej test pomiarowy jawnie zgłasza skip.

## Kryterium formalne

Sekcja 10 BRIEF wymaga >=95% trafień przy **<1%** fałszywych trafień i sygnale
<=400 ms. Nadal potrzeba prawdziwego nagrania loopback WAV 20-30 min oraz ręcznie
opisanego ground truth. Trzeba zmierzyć muzykę i efekty, nieznane kwestie oraz
trafienia na poziomie zdarzeń, a następnie dostroić i niezależnie zweryfikować
matcher. Obecny spadek przy silnym szumie jest istotnym ryzykiem. M2 pozostaje wstrzymane.

