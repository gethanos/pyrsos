; SPDX-License-Identifier: AGPL-3.0-or-later
; The installer of Pyrsos for Windows (decision 0162). build.py calls it, with
; VERSION, WHOLE (the folder to install) and OUT (the installer's file).
; For one user, without an administrator, always into the same folder. The station
; file and the messages are in the user's own folder: nothing here touches them.
Unicode true
SetCompressor /SOLID lzma
ManifestDPIAware true
RequestExecutionLevel user
!include MUI2.nsh
!include LogicLib.nsh
!include WinVer.nsh
!include x64.nsh

!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Pyrsos"
!define ICONS "$SMPROGRAMS\Pyrsos"
!define START '"$INSTDIR\python\pythonw.exe" "-I -m pyrsos.start_menu'

Name "Pyrsos"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\Pyrsos"
SetFont "Segoe UI" 9 ; the font of Windows 10 and 11, with its Greek
BrandingText "Pyrsos ${VERSION}, SV1TEU"
VIProductVersion "${VERSION}.0"
VIAddVersionKey ProductName "Pyrsos"
VIAddVersionKey ProductVersion "${VERSION}"
VIAddVersionKey FileVersion "${VERSION}"
VIAddVersionKey FileDescription "Pyrsos Setup"
VIAddVersionKey LegalCopyright "Athanasios Antonios Georgalas (SV1TEU), AGPL-3.0-or-later"

!define MUI_ICON "${WHOLE}/pyrsos.ico"
!define MUI_UNICON "${WHOLE}/pyrsos.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${__FILEDIR__}/side.bmp"
!define MUI_WELCOMEPAGE_TITLE "$(WELCOME_TITLE)"
!define MUI_WELCOMEPAGE_TEXT "$(WELCOME)"
!define MUI_FINISHPAGE_TITLE "$(FINISH_TITLE)"
!define MUI_FINISHPAGE_TEXT "$(FINISH)"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "$(RUN_NOW)"
!define MUI_FINISHPAGE_RUN_FUNCTION StartPyrsos
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "Greek"
!insertmacro MUI_LANGUAGE "Spanish"

LangString WELCOME_TITLE ${LANG_ENGLISH} "Pyrsos ${VERSION}"
LangString WELCOME_TITLE ${LANG_GREEK} "Pyrsos ${VERSION}"
LangString WELCOME_TITLE ${LANG_SPANISH} "Pyrsos ${VERSION}"
LangString WELCOME ${LANG_ENGLISH} "This installs Pyrsos for you on this computer. It needs no internet and no administrator.$\r$\n$\r$\nYour radio and its cable need the driver of their maker, so that Windows shows their COM port.$\r$\n$\r$\nPyrsos is experimental. Before you start it with a radio, connect an antenna or a dummy load and set a low power."
LangString WELCOME ${LANG_GREEK} "Θα εγκατασταθεί το Pyrsos για εσάς σε αυτόν τον υπολογιστή. Δεν χρειάζεται διαδίκτυο ούτε διαχειριστής.$\r$\n$\r$\nΟ πομποδέκτης και το καλώδιό του χρειάζονται τον οδηγό του κατασκευαστή τους, ώστε τα Windows να δείχνουν τη θύρα COM.$\r$\n$\r$\nΤο Pyrsos είναι πειραματικό. Πριν το ξεκινήσετε με πομποδέκτη, συνδέστε κεραία ή τεχνητό φορτίο και ρυθμίστε χαμηλή ισχύ."
LangString WELCOME ${LANG_SPANISH} "Se instalará Pyrsos para usted en este ordenador. No necesita internet ni administrador.$\r$\n$\r$\nSu radio y su cable necesitan el controlador de su fabricante, para que Windows muestre su puerto COM.$\r$\n$\r$\nPyrsos es experimental. Antes de iniciarlo con una radio, conecte una antena o una carga ficticia y ponga baja potencia."
LangString FINISH_TITLE ${LANG_ENGLISH} "Pyrsos is installed"
LangString FINISH_TITLE ${LANG_GREEK} "Το Pyrsos εγκαταστάθηκε"
LangString FINISH_TITLE ${LANG_SPANISH} "Pyrsos está instalado"
LangString FINISH ${LANG_ENGLISH} "You find it in the Start menu, under Pyrsos. Its page opens in your browser, and while it runs there is a flame beside the clock.$\r$\n$\r$\nThere is also a demo without a radio."
LangString FINISH ${LANG_GREEK} "Θα το βρείτε στο μενού Έναρξη, στο Pyrsos. Η σελίδα του ανοίγει στον browser, και όσο λειτουργεί υπάρχει μια φλόγα δίπλα στο ρολόι.$\r$\n$\r$\nΥπάρχει και επίδειξη χωρίς πομποδέκτη."
LangString FINISH ${LANG_SPANISH} "Lo encontrará en el menú Inicio, en Pyrsos. Su página se abre en el navegador y, mientras funciona, hay una llama junto al reloj.$\r$\n$\r$\nTambién hay una demo sin radio."
LangString RUN_NOW ${LANG_ENGLISH} "Start Pyrsos with my radio now"
LangString RUN_NOW ${LANG_GREEK} "Εκκίνηση του Pyrsos με τον πομποδέκτη μου τώρα"
LangString RUN_NOW ${LANG_SPANISH} "Iniciar ahora Pyrsos con mi radio"
LangString RUNS ${LANG_ENGLISH} "Pyrsos is running. Right-click the flame beside the clock, choose Exit, then press Retry."
LangString RUNS ${LANG_GREEK} "Το Pyrsos εκτελείται. Κάντε δεξί κλικ στη φλόγα δίπλα στο ρολόι, επιλέξτε Έξοδος και πατήστε Επανάληψη."
LangString RUNS ${LANG_SPANISH} "Pyrsos está en marcha. Haga clic con el botón derecho en la llama junto al reloj, elija Salir y pulse Reintentar."
LangString TOO_OLD ${LANG_ENGLISH} "Pyrsos needs 64-bit Windows 10 or 11."
LangString TOO_OLD ${LANG_GREEK} "Το Pyrsos χρειάζεται Windows 10 ή 11 των 64 bit."
LangString TOO_OLD ${LANG_SPANISH} "Pyrsos necesita Windows 10 u 11 de 64 bits."
LangString DEMO ${LANG_ENGLISH} "Pyrsos demo (no radio)"
LangString DEMO ${LANG_GREEK} "Pyrsos, επίδειξη χωρίς πομποδέκτη"
LangString DEMO ${LANG_SPANISH} "Demo de Pyrsos (sin radio)"
LangString REPORT ${LANG_ENGLISH} "Pyrsos report after a test"
LangString REPORT ${LANG_GREEK} "Pyrsos, αναφορά μετά από δοκιμή"
LangString REPORT ${LANG_SPANISH} "Pyrsos, informe tras una prueba"
LangString STAYS ${LANG_ENGLISH} "Pyrsos is removed. Your station file and your messages stay in your user folder: pyrsos-station.toml, and the files whose names begin with gateway."
LangString STAYS ${LANG_GREEK} "Το Pyrsos απεγκαταστάθηκε. Το αρχείο του σταθμού και τα μηνύματά σας παραμένουν στον φάκελο του χρήστη σας: το pyrsos-station.toml και τα αρχεία που το όνομά τους αρχίζει από gateway."
LangString STAYS ${LANG_SPANISH} "Pyrsos se ha desinstalado. El archivo de su estación y sus mensajes permanecen en su carpeta de usuario: pyrsos-station.toml y los archivos cuyo nombre empieza por gateway."

; A library that a program uses cannot be opened for writing.
!macro NOT_WHILE_IT_RUNS
  ${DoWhile} ${FileExists} "$INSTDIR\python\python312.dll"
    ClearErrors
    FileOpen $0 "$INSTDIR\python\python312.dll" a
    ${IfNot} ${Errors}
      FileClose $0
      ${ExitDo}
    ${EndIf}
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$(RUNS)" /SD IDCANCEL IDRETRY +3
    SetErrorLevel 2
    Quit
  ${Loop}
!macroend

Function .onInit
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "$(TOO_OLD)" /SD IDOK
    SetErrorLevel 1
    Quit
  ${EndIf}
FunctionEnd

Function StartPyrsos ; itself: what the shell starts may be lost when Setup ends at once
  SetOutPath "$PROFILE"
  Exec '"$INSTDIR\python\pythonw.exe" -I -m pyrsos.start_menu station'
FunctionEnd

Section
  !insertmacro NOT_WHILE_IT_RUNS
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\hamlib"
  RMDir /r "${ICONS}"
  SetOutPath "$INSTDIR"
  File /r "${WHOLE}/*"
  WriteUninstaller "$INSTDIR\uninstall.exe"

  CreateDirectory "${ICONS}"
  SetOutPath "$PROFILE" ; where the programs start
  CreateShortcut "${ICONS}\Pyrsos.lnk" ${START} station" "$INSTDIR\pyrsos.ico"
  CreateShortcut "${ICONS}\$(DEMO).lnk" ${START} demo" "$INSTDIR\pyrsos.ico"
  CreateShortcut "${ICONS}\$(REPORT).lnk" ${START} report" "$INSTDIR\pyrsos.ico"

  WriteRegStr HKCU "${KEY}" DisplayName "Pyrsos"
  WriteRegStr HKCU "${KEY}" DisplayVersion "${VERSION}"
  WriteRegStr HKCU "${KEY}" DisplayIcon "$INSTDIR\pyrsos.ico"
  WriteRegStr HKCU "${KEY}" Publisher "SV1TEU"
  WriteRegStr HKCU "${KEY}" URLInfoAbout "https://pyrsos.sv1teu.me"
  WriteRegStr HKCU "${KEY}" InstallLocation "$INSTDIR"
  WriteRegStr HKCU "${KEY}" UninstallString '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${KEY}" QuietUninstallString '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU "${KEY}" NoModify 1
  WriteRegDWORD HKCU "${KEY}" NoRepair 1
  SectionGetSize 0 $0
  WriteRegDWORD HKCU "${KEY}" EstimatedSize $0
SectionEnd

Section Uninstall
  !insertmacro NOT_WHILE_IT_RUNS
  RMDir /r "${ICONS}"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\hamlib"
  Delete "$INSTDIR\pyrsos.ico"
  Delete "$INSTDIR\pyrsos-commit.txt"
  Delete "$INSTDIR\LICENSE.txt"
  Delete "$INSTDIR\LICENSES-parts.txt"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  RMDir /r "$LOCALAPPDATA\Pyrsos\demo"
  Delete "$LOCALAPPDATA\Pyrsos\*.log"
  RMDir "$LOCALAPPDATA\Pyrsos"
  DeleteRegKey HKCU "${KEY}"
  MessageBox MB_ICONINFORMATION "$(STAYS)" /SD IDOK
SectionEnd
