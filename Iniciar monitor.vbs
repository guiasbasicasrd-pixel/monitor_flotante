' Lanza el monitor flotante sin mostrar ninguna ventana de consola.
Option Explicit
Dim fso, shell, base, script, pythonw
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

base = fso.GetParentFolderName(WScript.ScriptFullName)
script = fso.BuildPath(base, "monitor.py")
shell.CurrentDirectory = base

pythonw = "C:\Program Files\Python312\pythonw.exe"
If Not fso.FileExists(pythonw) Then
    pythonw = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe")
End If
If Not fso.FileExists(pythonw) Then
    pythonw = "pythonw.exe"
End If

shell.Run """" & pythonw & """ """ & script & """", 0, False
