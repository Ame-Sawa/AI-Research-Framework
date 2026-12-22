Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = shell.ExpandEnvironmentStrings("%CONTEXT_METER_PYTHON%")
If pyw = "%CONTEXT_METER_PYTHON%" Or pyw = "" Then
    conda = shell.ExpandEnvironmentStrings("%CONDA_PREFIX%")
    If conda <> "%CONDA_PREFIX%" And conda <> "" And fso.FileExists(conda & "\pythonw.exe") Then
        pyw = conda & "\pythonw.exe"
    Else
        pyw = "pythonw"
    End If
End If
shell.Run """" & pyw & """ """ & dir & "\overlay.py""", 0, False
