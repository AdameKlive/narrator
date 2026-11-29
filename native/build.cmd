@echo off
rem Budowanie tylko wlasnego proxy i harnessu x64.
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x64
if errorlevel 1 exit /b %errorlevel%
cmake -S "%~dp0." -B "%~dp0build" -G "NMake Makefiles" -DCMAKE_BUILD_TYPE=RelWithDebInfo
if errorlevel 1 exit /b %errorlevel%
cmake --build "%~dp0build"
exit /b %errorlevel%

