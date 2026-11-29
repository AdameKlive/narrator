; Zachowaj argumenty ABI x64, rejestry SSE i argumenty na stosie.
EXTERN ResolveVersion:PROC
.code
resolve_thunk PROC FRAME
 sub rsp, 0A8h
 .allocstack 0A8h
 .endprolog
 mov [rsp+20h], rcx
 mov [rsp+28h], rdx
 mov [rsp+30h], r8
 mov [rsp+38h], r9
 movdqu [rsp+40h], xmm0
 movdqu [rsp+50h], xmm1
 movdqu [rsp+60h], xmm2
 movdqu [rsp+70h], xmm3
 mov ecx, r10d
 call ResolveVersion
 mov rcx, [rsp+20h]
 mov rdx, [rsp+28h]
 mov r8, [rsp+30h]
 mov r9, [rsp+38h]
 movdqu xmm0, [rsp+40h]
 movdqu xmm1, [rsp+50h]
 movdqu xmm2, [rsp+60h]
 movdqu xmm3, [rsp+70h]
 add rsp, 0A8h
 jmp rax
resolve_thunk ENDP
proxy_GetFileVersionInfoA PROC
 mov r10d, 0
 jmp resolve_thunk
proxy_GetFileVersionInfoA ENDP
proxy_GetFileVersionInfoByHandle PROC
 mov r10d, 1
 jmp resolve_thunk
proxy_GetFileVersionInfoByHandle ENDP
proxy_GetFileVersionInfoExA PROC
 mov r10d, 2
 jmp resolve_thunk
proxy_GetFileVersionInfoExA ENDP
proxy_GetFileVersionInfoExW PROC
 mov r10d, 3
 jmp resolve_thunk
proxy_GetFileVersionInfoExW ENDP
proxy_GetFileVersionInfoSizeA PROC
 mov r10d, 4
 jmp resolve_thunk
proxy_GetFileVersionInfoSizeA ENDP
proxy_GetFileVersionInfoSizeExA PROC
 mov r10d, 5
 jmp resolve_thunk
proxy_GetFileVersionInfoSizeExA ENDP
proxy_GetFileVersionInfoSizeExW PROC
 mov r10d, 6
 jmp resolve_thunk
proxy_GetFileVersionInfoSizeExW ENDP
proxy_GetFileVersionInfoSizeW PROC
 mov r10d, 7
 jmp resolve_thunk
proxy_GetFileVersionInfoSizeW ENDP
proxy_GetFileVersionInfoW PROC
 mov r10d, 8
 jmp resolve_thunk
proxy_GetFileVersionInfoW ENDP
proxy_VerFindFileA PROC
 mov r10d, 9
 jmp resolve_thunk
proxy_VerFindFileA ENDP
proxy_VerFindFileW PROC
 mov r10d, 10
 jmp resolve_thunk
proxy_VerFindFileW ENDP
proxy_VerInstallFileA PROC
 mov r10d, 11
 jmp resolve_thunk
proxy_VerInstallFileA ENDP
proxy_VerInstallFileW PROC
 mov r10d, 12
 jmp resolve_thunk
proxy_VerInstallFileW ENDP
proxy_VerLanguageNameA PROC
 mov r10d, 13
 jmp resolve_thunk
proxy_VerLanguageNameA ENDP
proxy_VerLanguageNameW PROC
 mov r10d, 14
 jmp resolve_thunk
proxy_VerLanguageNameW ENDP
proxy_VerQueryValueA PROC
 mov r10d, 15
 jmp resolve_thunk
proxy_VerQueryValueA ENDP
proxy_VerQueryValueW PROC
 mov r10d, 16
 jmp resolve_thunk
proxy_VerQueryValueW ENDP
END
