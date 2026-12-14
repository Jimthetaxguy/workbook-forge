Attribute VB_Name = "ObserveManifest"
' Workbook Forge — Excel Desktop manual observer (VBA).
' Paste into a module in a trusted workbook, or import this .bas file.
' Does not read licence info, usernames, or home paths.
'
' Usage:
'   1. Close other workbooks.
'   2. Open one synthetic workbook from the generated manifest folder.
'   3. Edit OBSERVE_REFS below (or pass a comma-separated list to ObserveRefs).
'   4. Run ObserveAndDump. It forces Application.CalculateFullRebuild and
'      writes <workbook-basename>.dump.json beside the workbook (basename only
'      inside the JSON).
'   5. On the repo machine:
'        python -m tools.excel_desktop observe --manifest MANIFEST.json \
'          --driver manual --workbook-id <id> --manual-dump <dump.json>

Option Explicit

' Example refs — replace with the manifest "observe" list for the open workbook.
Public Const OBSERVE_REFS As String = "Sheet1!A1,Sheet1!B1"

Public Sub ObserveAndDump()
    ObserveRefs OBSERVE_REFS
End Sub

Public Sub ObserveRefs(ByVal refList As String)
    Dim refs() As String
    Dim i As Long
    Dim parts() As String
    Dim sheetName As String
    Dim address As String
    Dim cellValue As Variant
    Dim cellText As String
    Dim lines As String
    Dim outPath As String
    Dim fNum As Integer
    Dim book As Workbook

    Set book = ActiveWorkbook
    If book Is Nothing Then
        MsgBox "Open a synthetic workbook first.", vbExclamation
        Exit Sub
    End If

    Application.CalculateFullRebuild

    refs = Split(refList, ",")
    lines = "{" & vbCrLf
    lines = lines & "  ""driver"": ""manual_vba""," & vbCrLf
    lines = lines & "  ""excel_version"": """ & Replace(Application.Version, """", "") & """," & vbCrLf
    lines = lines & "  ""full_recalc"": true," & vbCrLf
    lines = lines & "  ""workbook"": """ & Replace(book.Name, """", "") & """," & vbCrLf
    lines = lines & "  ""cells"": {" & vbCrLf

    For i = LBound(refs) To UBound(refs)
        parts = Split(Trim$(refs(i)), "!")
        If UBound(parts) <> 1 Then GoTo NextRef
        sheetName = parts(0)
        address = parts(1)
        On Error Resume Next
        cellValue = book.Worksheets(sheetName).Range(address).Value
        cellText = book.Worksheets(sheetName).Range(address).Text
        On Error GoTo 0
        lines = lines & "    """ & sheetName & "!" & address & """: "
        If IsError(cellValue) Then
            lines = lines & """" & JsonEscape(CStr(cellText)) & """"
        ElseIf IsEmpty(cellValue) Then
            lines = lines & "null"
        ElseIf VarType(cellValue) = vbBoolean Then
            lines = lines & IIf(cellValue, "true", "false")
        ElseIf IsNumeric(cellValue) Then
            lines = lines & Replace(CStr(cellValue), ",", ".")
        Else
            lines = lines & """" & JsonEscape(CStr(cellValue)) & """"
        End If
        If i < UBound(refs) Then
            lines = lines & "," & vbCrLf
        Else
            lines = lines & vbCrLf
        End If
NextRef:
    Next i

    lines = lines & "  }" & vbCrLf & "}" & vbCrLf

    outPath = book.Path & Application.PathSeparator & _
        Left$(book.Name, InStrRev(book.Name, ".") - 1) & ".dump.json"
    fNum = FreeFile
    Open outPath For Output As #fNum
    Print #fNum, lines
    Close #fNum
    MsgBox "Wrote dump (basename recorded in JSON). Import with tools.excel_desktop observe --driver manual.", vbInformation
End Sub

Private Function JsonEscape(ByVal text As String) As String
    Dim out As String
    out = Replace(text, "\", "\\")
    out = Replace(out, """", "\""")
    out = Replace(out, vbCrLf, "\n")
    out = Replace(out, vbCr, "\n")
    out = Replace(out, vbLf, "\n")
    JsonEscape = out
End Function
