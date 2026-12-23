; The runtime is installed unpacked, because a single file would unpack itself at
; every start. Each version has its own folder: an agent can keep the MCP server
; of the previous version open during an update, and its files must stay whole.
!ifndef DATAPYN_RUNTIME
  !define DATAPYN_RUNTIME "${__FILEDIR__}\..\..\..\build\tauri-runtime\x86_64-pc-windows-msvc\dist\datapyn-runtime"
!endif

!macro DATAPYN_INSTALL_RUNTIME
  Push $0
  Push $1
  Push $2
  SetOutPath "$INSTDIR\datapyn-runtime\${VERSION}"
  ; Installing the same version again: a file in use already has this content.
  SetOverwrite try
  File /r "${DATAPYN_RUNTIME}\*"
  SetOverwrite on
  SetOutPath "$INSTDIR"

  ; The PATH gets a folder with nothing but the command. Windows does not let a
  ; program in use be replaced, but it can be renamed.
  CreateDirectory "$INSTDIR\bin"
  GetTempFileName $0 "$INSTDIR\bin"
  Delete "$0"
  Rename "$INSTDIR\bin\datapyn.exe" "$0"
  Rename "$INSTDIR\datapyn.exe" "$INSTDIR\bin\datapyn.exe"
  Delete "$INSTDIR\bin\ns*.tmp"

  ; Versions up to 1.2.0 had a single file. The runtime of another version goes
  ; away unless it is in use, which is when its program cannot be deleted.
  Delete "$INSTDIR\datapyn-runtime.exe"
  FindFirst $0 $1 "$INSTDIR\datapyn-runtime\*"
  ${DoWhile} $1 != ""
    ${If} $1 != "."
    ${AndIf} $1 != ".."
    ${AndIf} $1 != "${VERSION}"
      ClearErrors
      Delete "$INSTDIR\datapyn-runtime\$1\datapyn-runtime.exe"
      ${IfNot} ${Errors}
        RMDir /r "$INSTDIR\datapyn-runtime\$1"
      ${EndIf}
    ${EndIf}
    FindNext $0 $1
  ${Loop}
  FindClose $0

  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD SHCTX "${UNINSTKEY}" "EstimatedSize" $0
  Pop $2
  Pop $1
  Pop $0
!macroend

!macro DATAPYN_REMOVE_RUNTIME
  Push $0
  ${If} $UpdateMode <> 1
    nsExec::Exec '"$INSTDIR\datapyn-runtime\${VERSION}\datapyn-runtime.exe" --forget-command "$INSTDIR\bin\datapyn.exe"'
    Pop $0
  ${EndIf}
  ; An agent can still have the server open. End only what runs from this folder.
  ; Only the 64-bit PowerShell sees where these processes run from.
  StrCpy $0 "$SYSDIR"
  ${If} ${FileExists} "$WINDIR\Sysnative\*.*"
    StrCpy $0 "$WINDIR\Sysnative"
  ${EndIf}
  System::Call 'kernel32::SetEnvironmentVariable(t "DATAPYN_INSTALLATION", t "$INSTDIR\")'
  nsExec::Exec `"$0\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "Get-Process datapyn, datapyn-runtime -ErrorAction SilentlyContinue | Where-Object { $$_.Path -and $$_.Path.StartsWith($$env:DATAPYN_INSTALLATION, 'OrdinalIgnoreCase') } | Stop-Process -Force -PassThru | Wait-Process -Timeout 10"`
  Pop $0
  Delete "$INSTDIR\bin\datapyn.exe"
  Delete "$INSTDIR\bin\ns*.tmp"
  RMDir "$INSTDIR\bin"
  RMDir /r "$INSTDIR\datapyn-runtime"
  RMDir "$INSTDIR"
  Pop $0
!macroend
