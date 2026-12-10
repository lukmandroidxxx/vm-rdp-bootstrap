Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
cmd = "pythonw """ & dir & "\vm_tools_suite.py""" 
WshShell.CurrentDirectory = dir
WshShell.Run cmd, 0, False
