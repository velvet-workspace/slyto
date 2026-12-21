# Reuses Core packages/vfharness/devtools/pilots/cua/cp057/calc.ps1:
# identity/console/idle checks and ephemeral LIMITED Interactive controller/child.
# Task action cmdlets avoid schtasks /TR's short command-line limit.
# https://learn.microsoft.com/powershell/module/scheduledtasks/new-scheduledtaskprincipal
# https://learn.microsoft.com/powershell/module/scheduledtasks/new-scheduledtaskaction
[CmdletBinding()]
param(
 [ValidateSet('Controller','Child')][string]$Mode='Controller',
 [Parameter(Mandatory=$true)][string]$RequestPath,
 [Parameter(Mandatory=$true)][string]$RequestSha256,
 [Parameter(Mandatory=$true)][string]$SourceSha256,
 [string]$ContextSha256=''
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$Schema='velvetos.universal_slicer.windows_ui.v1'
$IdleGateSeconds=120
$AttemptRoot=Split-Path -Parent $RequestPath
$ReceiptPath=Join-Path $AttemptRoot 'receipt.json'
$ContextPath=Join-Path $AttemptRoot 'context.json'
$WorkerIdentityPath=Join-Path $AttemptRoot 'worker-identity.json'
$Utf8=New-Object Text.UTF8Encoding($false)
$script:OwnedInputTick=$null
$script:OwnedInputDeadline=$null
$script:OwnedInputEvents=New-Object 'System.Collections.Generic.List[object]'
$script:ObservationSequence=0
$script:UiStepSequence=0
$script:EditorSequence=0
$script:SaveSequence=0

function Refuse([string]$Reason) { throw ('REFUSED_'+$Reason) }
function Digest([string]$Path) { return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }
function Write-Record([string]$Path,$Value) {
 if(Test-Path -LiteralPath $Path){Refuse 'RECORD_ALREADY_EXISTS'}
 $temporary=$Path+'.pending'
 [IO.File]::WriteAllText($temporary,($Value|ConvertTo-Json -Depth 30)+[Environment]::NewLine,$Utf8)
 Move-Item -LiteralPath $temporary -Destination $Path -ErrorAction Stop
}
function Trace-Observation([string]$Phase,$Detail) {
 # Bounded append-only breadcrumbs survive a blocked cross-process UIA provider.
 # This is diagnostic output, never authorization to replay a command.
 if($script:ObservationSequence -ge 4096){return}
 $script:ObservationSequence++
 $row=[ordered]@{sequence=$script:ObservationSequence;utc=[DateTime]::UtcNow.ToString('o');phase=$Phase;
  request_sha256=$RequestSha256;source_sha256=$SourceSha256;detail=$Detail}
 [IO.File]::AppendAllText((Join-Path $AttemptRoot 'observation-phases.jsonl'),
  ($row | ConvertTo-Json -Depth 8 -Compress)+[Environment]::NewLine,$Utf8)
}
function Identity {
 $id=[Security.Principal.WindowsIdentity]::GetCurrent()
 $principal=New-Object Security.Principal.WindowsPrincipal($id)
 return [ordered]@{user=$id.Name;sid=$id.User.Value;system=[bool]$id.IsSystem
  elevated=[bool]$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  session=[int](Get-Process -Id $PID).SessionId;apartment=[Threading.Thread]::CurrentThread.GetApartmentState().ToString()}
}
function Ensure-Native {
 if('UniversalSlicerWindowsNative' -as [type]){return}
 Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class UniversalSlicerWindowsNative {
 [DllImport("kernel32.dll")] public static extern UInt32 WTSGetActiveConsoleSessionId();
 [StructLayout(LayoutKind.Sequential)] public struct LASTINPUTINFO {public UInt32 cbSize;public UInt32 dwTime;}
 [DllImport("user32.dll",SetLastError=true)] public static extern bool GetLastInputInfo(ref LASTINPUTINFO value);
 [DllImport("kernel32.dll")] public static extern UInt32 GetTickCount();
 public delegate bool EnumWindowsProc(IntPtr window,IntPtr value);
 [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc callback,IntPtr value);
 [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr parent,EnumWindowsProc callback,IntPtr value);
 [DllImport("user32.dll")] public static extern UInt32 GetWindowThreadProcessId(IntPtr window,out UInt32 process);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
 [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr window,IntPtr dc,UInt32 flags);
 [StructLayout(LayoutKind.Sequential)] public struct RECT {public int Left,Top,Right,Bottom;}
 [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr window,out RECT rect);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
 [DllImport("user32.dll",SetLastError=true)] static extern IntPtr SetFocus(IntPtr window);
 [DllImport("user32.dll")] public static extern bool IsChild(IntPtr parent,IntPtr child);
 [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr window);
 [DllImport("kernel32.dll")] static extern UInt32 GetCurrentThreadId();
 [DllImport("user32.dll",SetLastError=true)] static extern bool AttachThreadInput(UInt32 source,UInt32 target,bool attach);
 [StructLayout(LayoutKind.Sequential)] struct POINT {public Int32 x,y;}
 [StructLayout(LayoutKind.Sequential)] struct MSG {public IntPtr window;public UInt32 message;public UIntPtr wParam;public IntPtr lParam;public UInt32 time;public POINT point;public UInt32 privateValue;}
 [DllImport("user32.dll")] static extern bool PeekMessage(out MSG message,IntPtr window,UInt32 first,UInt32 last,UInt32 flags);
 [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
 [StructLayout(LayoutKind.Sequential)] struct GUITHREADINFO {
  public UInt32 cbSize,flags; public IntPtr active,focus,capture,menuOwner,moveSize,caret; public RECT caretRect;
 }
 [DllImport("user32.dll")] static extern bool GetGUIThreadInfo(UInt32 thread,ref GUITHREADINFO info);
 public static IntPtr ForegroundFocus() {
  var info=new GUITHREADINFO();info.cbSize=(UInt32)Marshal.SizeOf(typeof(GUITHREADINFO));
  if(!GetGUIThreadInfo(0,ref info))throw new InvalidOperationException("Foreground focus unavailable");
  return info.focus;
 }
 public static string FocusObservedCanvas(IntPtr main,IntPtr canvas,int process) {
  UInt32 mainOwner,canvasOwner;GetWindowThreadProcessId(main,out mainOwner);
  UInt32 targetThread=GetWindowThreadProcessId(canvas,out canvasOwner);
  if(mainOwner!=(UInt32)process || canvasOwner!=(UInt32)process || GetForegroundWindow()!=main ||
     !IsChild(main,canvas) || !IsWindowVisible(canvas) || !IsWindowEnabled(canvas))
   throw new InvalidOperationException("Observed canvas identity or foreground changed");
  if(ForegroundFocus()==canvas)return "already_focused";
  UInt32 sourceThread=GetCurrentThreadId();bool attached=false;
  try {
   if(sourceThread!=targetThread) {
    // PeekMessage creates this worker's message queue, required by AttachThreadInput.
    MSG unused;PeekMessage(out unused,IntPtr.Zero,0,0,0);
    if(!AttachThreadInput(sourceThread,targetThread,true))throw new InvalidOperationException("Owned canvas focus attachment refused");
    attached=true;
   }
   SetFocus(canvas);
  } finally {
   if(attached && !AttachThreadInput(sourceThread,targetThread,false))throw new InvalidOperationException("Owned canvas input attachment did not detach");
  }
  if(GetForegroundWindow()!=main || ForegroundFocus()!=canvas)throw new InvalidOperationException("Observed canvas focus did not verify");
  return attached?"SetFocus_with_temporary_owned_thread_attachment":"SetFocus";
 }
 [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT {public UInt16 vk,scan;public UInt32 flags,time;public UIntPtr extra;}
 [StructLayout(LayoutKind.Sequential)] struct MOUSEINPUT {public Int32 x,y;public UInt32 data,flags,time;public UIntPtr extra;}
 [StructLayout(LayoutKind.Explicit)] struct INPUTUNION {
  [FieldOffset(0)] public KEYBDINPUT keyboard;[FieldOffset(0)] public MOUSEINPUT mouse;
 }
 [StructLayout(LayoutKind.Sequential)] struct INPUT {public UInt32 type;public INPUTUNION input;}
 [DllImport("user32.dll",SetLastError=true)] static extern UInt32 SendInput(UInt32 count,INPUT[] input,int size);
 public static UInt32 LastInputTick() {
  var info=new LASTINPUTINFO();info.cbSize=(UInt32)Marshal.SizeOf(typeof(LASTINPUTINFO));
  if(!GetLastInputInfo(ref info))throw new InvalidOperationException("Last input unavailable");
  return info.dwTime;
 }
 // Fixed editor commands and Speed Dial keys only; no caller-supplied keycodes.
 // No caller-provided keycodes, coordinates or token changes.
 static INPUT KeyEvent(UInt16 key,bool up,UInt32 tick) {
  var e=new INPUT();e.type=1;e.input.keyboard.vk=key;e.input.keyboard.flags=up?2U:0U;e.input.keyboard.time=tick;return e;
 }
 public sealed class KeyDispatchObservation {
  public string utc,phase,error;public UInt16 key;public bool control,shift;
  public UInt32 previous_tick,expected_tick,sent_count,expected_count,foreground_after_pid;
  public long foreground_before,foreground_after;
  public List<UInt32> observed_ticks=new List<UInt32>();
 }
 public static readonly List<KeyDispatchObservation> KeyDispatches=new List<KeyDispatchObservation>();
 static void RecordKeyForeground(KeyDispatchObservation value) {
  var foreground=GetForegroundWindow();UInt32 owner;GetWindowThreadProcessId(foreground,out owner);
  value.foreground_after=foreground.ToInt64();value.foreground_after_pid=owner;
 }
 static UInt32 FixedKey(IntPtr foreground,int process,UInt16 key,bool control=false,bool shift=false) {
  UInt32 owner;GetWindowThreadProcessId(foreground,out owner);
  if(owner!=(UInt32)process || GetForegroundWindow()!=foreground)throw new InvalidOperationException("Owned foreground changed");
  foreach(var modifier in new int[]{16,17,18,91,92,1,2,4,key})
   if(GetAsyncKeyState(modifier)<0)throw new InvalidOperationException("A physical key or button is already down");
  UInt32 previous=LastInputTick(),tick=GetTickCount();
  var observation=new KeyDispatchObservation {utc=DateTime.UtcNow.ToString("o"),phase="prepared",key=key,
   control=control,shift=shift,previous_tick=previous,expected_tick=tick,foreground_before=foreground.ToInt64()};
  KeyDispatches.Add(observation);
  var sequence=new List<INPUT>();
  if(control)sequence.Add(KeyEvent(17,false,tick));
  if(shift)sequence.Add(KeyEvent(16,false,tick));
  sequence.Add(KeyEvent(key,false,tick));sequence.Add(KeyEvent(key,true,tick));
  if(shift)sequence.Add(KeyEvent(16,true,tick));
  if(control)sequence.Add(KeyEvent(17,true,tick));
  var events=sequence.ToArray();
  observation.expected_count=(UInt32)events.Length;
  if(GetForegroundWindow()!=foreground)throw new InvalidOperationException("Owned foreground changed");
  UInt32 sent=SendInput((UInt32)events.Length,events,Marshal.SizeOf(typeof(INPUT)));
  observation.sent_count=sent;observation.phase="input_submitted";RecordKeyForeground(observation);
  if(sent!=events.Length) {
   // Release only unmatched key-down events this call actually inserted.
   var held=new HashSet<UInt16>();
   for(int i=0;i<sent;i++){var k=events[i].input.keyboard;if(k.flags==0)held.Add(k.vk);else held.Remove(k.vk);}
   var releases=new List<INPUT>();foreach(var k in held)releases.Add(KeyEvent(k,true,GetTickCount()));
   if(releases.Count>0)SendInput((UInt32)releases.Count,releases.ToArray(),Marshal.SizeOf(typeof(INPUT)));
   observation.phase="failed";observation.error="Typed key input was not fully dispatched";
   throw new InvalidOperationException(observation.error);
  }
  for(int i=0;i<20;i++) {
   UInt32 observed=LastInputTick();
   observation.observed_ticks.Add(observed);RecordKeyForeground(observation);
   if(observed==tick){observation.phase="own_tick_verified";return tick;}
   if(observed!=previous){
    observation.phase="failed";observation.error="Input attribution unavailable during typed key";
    throw new InvalidOperationException(observation.error+": previous="+previous+" expected="+tick+" observed="+observed);
   }
   System.Threading.Thread.Sleep(10);
  }
  observation.phase="failed";observation.error="Typed key input tick not observed";
  throw new InvalidOperationException(observation.error);
 }
 public static UInt32 SpeedDialSpace(IntPtr foreground,int process) {return FixedKey(foreground,process,32);}
 public static UInt32 SpeedDialSelectSearch(IntPtr foreground,int process) {return FixedKey(foreground,process,65,true);}
 public static UInt32 SpeedDialOpenPluginsText(IntPtr foreground,int process) {
  // A fixed search query for an observed focused HTML field, never arbitrary text.
  UInt32 owner;GetWindowThreadProcessId(foreground,out owner);
  if(owner!=(UInt32)process || GetForegroundWindow()!=foreground)throw new InvalidOperationException("Owned search foreground changed");
  foreach(var modifier in new int[]{16,17,18,91,92,1,2,4})
   if(GetAsyncKeyState(modifier)<0)throw new InvalidOperationException("A physical key or button is already down");
  UInt32 previous=LastInputTick(),tick=GetTickCount();
  var observation=new KeyDispatchObservation {utc=DateTime.UtcNow.ToString("o"),phase="prepared",key=0,
   previous_tick=previous,expected_tick=tick,foreground_before=foreground.ToInt64()};
  KeyDispatches.Add(observation);
  var sequence=new List<INPUT>();
  foreach(char character in "Open Plugins") {
   var down=new INPUT();down.type=1;down.input.keyboard.scan=character;down.input.keyboard.flags=4;down.input.keyboard.time=tick;
   sequence.Add(down);var up=down;up.input.keyboard.flags=6;sequence.Add(up);
  }
  var events=sequence.ToArray();observation.expected_count=(UInt32)events.Length;
  if(GetForegroundWindow()!=foreground)throw new InvalidOperationException("Owned search foreground changed");
  UInt32 sent=SendInput((UInt32)events.Length,events,Marshal.SizeOf(typeof(INPUT)));
  observation.sent_count=sent;observation.phase="input_submitted";RecordKeyForeground(observation);
  if(sent!=events.Length) {
   if(sent%2==1){var release=events[sent-1];release.input.keyboard.flags=6;release.input.keyboard.time=GetTickCount();SendInput(1,new INPUT[]{release},Marshal.SizeOf(typeof(INPUT)));}
   observation.phase="failed";observation.error="Fixed search text was not fully dispatched";throw new InvalidOperationException(observation.error);
  }
  for(int i=0;i<20;i++) {
   UInt32 observed=LastInputTick();observation.observed_ticks.Add(observed);RecordKeyForeground(observation);
   if(observed==tick){observation.phase="own_tick_verified";return tick;}
   if(observed!=previous){observation.phase="failed";observation.error="Input attribution unavailable during fixed search text";throw new InvalidOperationException(observation.error);}
   System.Threading.Thread.Sleep(10);
  }
  observation.phase="failed";observation.error="Fixed search text input tick not observed";throw new InvalidOperationException(observation.error);
 }
 public static UInt32 SelectedActionEnter(IntPtr foreground,int process) {return FixedKey(foreground,process,13);}
 public static UInt32 ObservedFixtureNoSpace(IntPtr foreground,int process) {return FixedKey(foreground,process,32);}
 public static UInt32 EditorShortcut(IntPtr foreground,int process,string action) {
  switch(action) {
   case "select_all":return FixedKey(foreground,process,65,true);
   case "undo":return FixedKey(foreground,process,90,true);
   case "redo":return FixedKey(foreground,process,89,true);
   case "delete_selected":return FixedKey(foreground,process,46);
   case "clone_selected":return FixedKey(foreground,process,75,true);
   case "save_as":return FixedKey(foreground,process,83,true,true);
   default:throw new InvalidOperationException("Unregistered editor shortcut");
  }
 }
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassNameW(IntPtr window,StringBuilder text,int count);
 [DllImport("user32.dll",EntryPoint="SendMessageTimeoutW",CharSet=CharSet.Unicode,SetLastError=true)]
 static extern IntPtr SendTextTimeout(IntPtr window,UInt32 message,UIntPtr first,string text,UInt32 flags,UInt32 timeout,out UIntPtr result);
 [DllImport("user32.dll",EntryPoint="SendMessageTimeoutW",CharSet=CharSet.Unicode,SetLastError=true)]
 static extern IntPtr ReadTextTimeout(IntPtr window,UInt32 message,UIntPtr first,StringBuilder text,UInt32 flags,UInt32 timeout,out UIntPtr result);
 [DllImport("user32.dll",EntryPoint="SendMessageTimeoutW",SetLastError=true)]
 static extern IntPtr ClickTimeout(IntPtr window,UInt32 message,UIntPtr first,IntPtr second,UInt32 flags,UInt32 timeout,out UIntPtr result);
 [DllImport("user32.dll",EntryPoint="GetWindowLongPtrW")] static extern IntPtr GetWindowLongPtrW(IntPtr window,int index);
 public sealed class NativeControlObservation {
  public long handle,root_handle;public UInt32 process_id,root_process_id;public string class_name,root_class_name;
  public bool is_descendant,visible,enabled;public long style;
 }
 public static NativeControlObservation ObserveNativeControl(IntPtr root,IntPtr control) {
  UInt32 rootOwner,controlOwner;GetWindowThreadProcessId(root,out rootOwner);GetWindowThreadProcessId(control,out controlOwner);
  var name=new StringBuilder(256);GetClassNameW(control,name,name.Capacity);
  var rootClass=new StringBuilder(256);GetClassNameW(root,rootClass,rootClass.Capacity);
  return new NativeControlObservation {handle=control.ToInt64(),root_handle=root.ToInt64(),process_id=controlOwner,
   root_process_id=rootOwner,class_name=name.ToString(),root_class_name=rootClass.ToString(),
   is_descendant=IsChild(root,control),visible=IsWindowVisible(control),enabled=IsWindowEnabled(control),style=GetWindowLongPtrW(control,-16).ToInt64()};
 }
 public static NativeControlObservation[] ObservedWebViewRenderHosts(IntPtr window,IntPtr webview,int process) {
  UInt32 owner;GetWindowThreadProcessId(webview,out owner);
  UInt32 windowOwner;GetWindowThreadProcessId(window,out windowOwner);
  if(owner!=(UInt32)process || windowOwner!=(UInt32)process || !IsChild(window,webview) || !IsWindowVisible(webview))
   throw new InvalidOperationException("Observed owned WebView root changed");
  var rows=new List<NativeControlObservation>();int visited=0;
  EnumChildWindows(webview,(child,value)=> {
   if(++visited>256 || rows.Count>=16)return false;
   var row=ObserveNativeControl(window,child);
   if(row.class_name=="Chrome_RenderWidgetHostHWND" && row.is_descendant && IsChild(webview,child) && row.visible && row.enabled)rows.Add(row);
   return true;
  },IntPtr.Zero);
  return rows.ToArray();
 }
 static void ObservedDialogControl(IntPtr dialog,IntPtr control,int process,string controlClass) {
  UInt32 dialogOwner,controlOwner;GetWindowThreadProcessId(dialog,out dialogOwner);GetWindowThreadProcessId(control,out controlOwner);
  var name=new StringBuilder(256);GetClassNameW(control,name,name.Capacity);
  var dialogClass=new StringBuilder(256);GetClassNameW(dialog,dialogClass,dialogClass.Capacity);
  if(dialogOwner!=(UInt32)process || controlOwner!=(UInt32)process || dialogClass.ToString()!="#32770" ||
     !IsChild(dialog,control) || name.ToString()!=controlClass || !IsWindowVisible(control) || !IsWindowEnabled(control))
   throw new InvalidOperationException("Observed native dialog control changed: expected="+controlClass+" actual="+name+
    " dialogClass="+dialogClass+" dialogPid="+dialogOwner+" childPid="+controlOwner+
    " descendant="+IsChild(dialog,control)+" visible="+IsWindowVisible(control)+" enabled="+IsWindowEnabled(control));
 }
 static string ControlText(IntPtr control,int capacity) {
  var text=new StringBuilder(capacity);UIntPtr result;
  // GetWindowText cannot read another process's Edit control: use documented WM_GETTEXT.
  if(ReadTextTimeout(control,0x000D,(UIntPtr)capacity,text,0x0002,1500,out result)==IntPtr.Zero)
   throw new InvalidOperationException("Observed native control text read timed out");
  return text.ToString();
 }
 public static int ObservedRememberCheck(IntPtr dialog,IntPtr checkbox,int process) {
  ObservedDialogControl(dialog,checkbox,process,"Button");
  long type=GetWindowLongPtrW(checkbox,-16).ToInt64()&15;
  // BM_GETCHECK returns zero for unsupported owner-drawn buttons as well.
  // Never confuse that result with an observed unchecked preference.
  if(type!=2 && type!=3 && type!=5 && type!=6)throw new InvalidOperationException("Remember preference has no readable native check state; button type="+type);
  UIntPtr state;
  if(ClickTimeout(checkbox,0x00F0,UIntPtr.Zero,IntPtr.Zero,0x0002,1500,out state)==IntPtr.Zero)
   throw new InvalidOperationException("Remember preference check read timed out");
  return (int)state.ToUInt64();
 }
 public static string SetObservedFileName(IntPtr dialog,IntPtr host,IntPtr edit,int process,string value) {
  // IFileDialog's UIA AppControlHost is the observed native ComboBox HWND.
  ObservedDialogControl(dialog,host,process,"ComboBox");
  ObservedDialogControl(dialog,edit,process,"Edit");
  if(!IsChild(host,edit) || value==null || value.Length==0 || value.Length>32760 || value.IndexOfAny(new char[]{'\0','\r','\n'})>=0)
   throw new InvalidOperationException("Observed filename control ancestry or value invalid");
  UIntPtr result;
  if(SendTextTimeout(edit,0x000C,UIntPtr.Zero,value,0x0002,1500,out result)==IntPtr.Zero || result==UIntPtr.Zero)
   throw new InvalidOperationException("Observed filename set did not complete");
  string actual=ControlText(edit,value.Length+2);
  if(actual!=value)throw new InvalidOperationException("Observed filename readback mismatch");
  return actual;
 }
 public static string SetObservedCloneCount(IntPtr dialog,IntPtr edit,int process,int count) {
  ObservedDialogControl(dialog,edit,process,"Edit");
  if(ControlText(dialog,128)!="Number of copies:" || count<1 || count>1000)
   throw new InvalidOperationException("Observed native clone dialog changed");
  string value=count.ToString(System.Globalization.CultureInfo.InvariantCulture);UIntPtr result;
  if(SendTextTimeout(edit,0x000C,UIntPtr.Zero,value,0x0002,1500,out result)==IntPtr.Zero || result==UIntPtr.Zero)
   throw new InvalidOperationException("Observed clone count set did not complete");
  string actual=ControlText(edit,16);
  if(actual!=value)throw new InvalidOperationException("Observed clone count readback mismatch");
  return actual;
 }
 static void ClickObservedButton(IntPtr dialog,IntPtr button,int process,string caption) {
  ObservedDialogControl(dialog,button,process,"Button");
  if(ControlText(button,128).Replace("&","").Trim()!=caption)
   throw new InvalidOperationException("Observed button caption changed");
  if(GetForegroundWindow()!=dialog && !SetForegroundWindow(dialog))
   throw new InvalidOperationException("Owned dialog foreground not granted");
  if(GetForegroundWindow()!=dialog)throw new InvalidOperationException("Owned dialog foreground changed");
  UIntPtr result;
  if(ClickTimeout(button,0x00F5,UIntPtr.Zero,IntPtr.Zero,0x0002,2000,out result)==IntPtr.Zero)
   throw new InvalidOperationException("Observed button click completion uncertain; inspect actual dialog");
 }
 public static void ClickObservedSave(IntPtr dialog,IntPtr button,int process) {ClickObservedButton(dialog,button,process,"Save");}
 public static void ClickObservedCloneOK(IntPtr dialog,IntPtr button,int process) {
  if(ControlText(dialog,128)!="Number of copies:")throw new InvalidOperationException("Observed clone dialog title changed");
  ClickObservedButton(dialog,button,process,"OK");
 }
 [DllImport("user32.dll")] static extern IntPtr GetMenu(IntPtr window);
 [DllImport("user32.dll")] static extern IntPtr GetSubMenu(IntPtr menu,int position);
 [DllImport("user32.dll")] static extern int GetMenuItemCount(IntPtr menu);
 [DllImport("user32.dll")] static extern UInt32 GetMenuItemID(IntPtr menu,int position);
 [DllImport("user32.dll")] static extern UInt32 GetMenuState(IntPtr menu,UInt32 position,UInt32 flags);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetMenuStringW(IntPtr menu,UInt32 position,StringBuilder value,int count,UInt32 flags);
 public sealed class MenuObservation {
  public long window_handle,menu_handle; public int position,depth;
  public UInt32 command_id,state; public string caption; public bool has_submenu;
 }
 static void ReadMenu(IntPtr window,IntPtr menu,int depth,List<MenuObservation> rows) {
  if(menu==IntPtr.Zero || depth>8 || rows.Count>=256)return;
  int count=Math.Min(GetMenuItemCount(menu),256);
  for(int i=0;i<count && rows.Count<256;i++) {
   var label=new StringBuilder(512);GetMenuStringW(menu,(UInt32)i,label,label.Capacity,0x400);
   var submenu=GetSubMenu(menu,i);
   rows.Add(new MenuObservation {window_handle=window.ToInt64(),menu_handle=menu.ToInt64(),
    position=i,depth=depth,command_id=GetMenuItemID(menu,i),state=GetMenuState(menu,(UInt32)i,0x400),
    caption=label.ToString(),has_submenu=submenu!=IntPtr.Zero});
   ReadMenu(window,submenu,depth+1,rows);
  }
 }
 public static MenuObservation[] MenuObservations(int process) {
  var rows=new List<MenuObservation>();
  foreach(var window in OwnedWindows(process))ReadMenu(window,GetMenu(window),0,rows);
  return rows.ToArray();
 }
 [DllImport("shell32.dll",SetLastError=true)] static extern IntPtr CommandLineToArgvW([MarshalAs(UnmanagedType.LPWStr)]string command,out int count);
 [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr value);
 public static string[] Arguments(string command) {
  int count;var memory=CommandLineToArgvW(command,out count);
  if(memory==IntPtr.Zero)throw new InvalidOperationException("Cannot parse process arguments");
  try {
   var result=new string[count];
   for(int i=0;i<count;i++)result[i]=Marshal.PtrToStringUni(Marshal.ReadIntPtr(memory,i*IntPtr.Size));
   return result;
  } finally {LocalFree(memory);}
 }
 public static IntPtr[] OwnedWindows(int process) {
  var rows=new List<IntPtr>();
  EnumWindows(delegate(IntPtr window,IntPtr value) {
   UInt32 found;GetWindowThreadProcessId(window,out found);
   if(found==(UInt32)process && IsWindowVisible(window) && rows.Count<16)rows.Add(window);
   return true;
  },IntPtr.Zero);
  return rows.ToArray();
 }
}
'@
}
function Console-Owner {
 Ensure-Native
 $session=[uint32][UniversalSlicerWindowsNative]::WTSGetActiveConsoleSessionId()
 if($session -eq 0 -or $session -eq [uint32]::MaxValue){Refuse 'CONSOLE_SESSION_UNAVAILABLE'}
 $owners=@()
 foreach($process in @(Get-CimInstance Win32_Process -Filter "Name='explorer.exe'" | Where-Object {$_.SessionId -eq $session})){
  $owner=Invoke-CimMethod -InputObject $process -MethodName GetOwner
  $sid=Invoke-CimMethod -InputObject $process -MethodName GetOwnerSid
  if($owner.ReturnValue -ne 0 -or $sid.ReturnValue -ne 0){Refuse 'CONSOLE_OWNER_UNAVAILABLE'}
  $owners+=([pscustomobject]@{user=([string]$owner.Domain+'\'+[string]$owner.User);sid=[string]$sid.Sid})
 }
 $owners=@($owners | Sort-Object sid -Unique)
 if($owners.Count -ne 1){Refuse 'CONSOLE_OWNER_AMBIGUOUS'}
 return [ordered]@{session=[int]$session;user=$owners[0].user;sid=$owners[0].sid}
}
function IdleSeconds {
 Ensure-Native
 $li=New-Object UniversalSlicerWindowsNative+LASTINPUTINFO
 $li.cbSize=8
 if(-not [UniversalSlicerWindowsNative]::GetLastInputInfo([ref]$li)){Refuse 'IDLE_API_UNAVAILABLE'}
 $now=[uint64][UniversalSlicerWindowsNative]::GetTickCount()
 return [math]::Round((($now+4294967296-[uint64]$li.dwTime)%4294967296)/1000,2)
}
function Input-ContinuationAllowed([uint32]$Observed,[uint32]$Expected,[DateTime]$Deadline,[DateTime]$Now) {
 return ($Observed -eq $Expected -and $Now -le $Deadline)
}
function Check-Idle {
 if($null -ne $script:OwnedInputTick){
  if(-not (Input-ContinuationAllowed ([UniversalSlicerWindowsNative]::LastInputTick()) $script:OwnedInputTick $script:OwnedInputDeadline ([DateTime]::UtcNow))){Refuse 'UNRELATED_INPUT_OR_ACTION_DEADLINE'}
 } elseif((IdleSeconds) -lt $IdleGateSeconds){Refuse 'USER_ACTIVE'}
}
function Check-Contained([string]$Path,[string]$Root) {
 $full=[IO.Path]::GetFullPath($Path)
 $base=[IO.Path]::GetFullPath($Root).TrimEnd('\')+'\'
 if(-not $full.StartsWith($base,[StringComparison]::OrdinalIgnoreCase)){Refuse 'PATH_OUTSIDE_WORKSPACE'}
 $cursor=$full
 while(-not [string]::IsNullOrEmpty($cursor)){
  if(Test-Path -LiteralPath $cursor){
   if(((Get-Item -LiteralPath $cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0){Refuse 'REPARSE_PATH'}
  }
  $cursor=Split-Path -Parent $cursor
 }
 return $full
}
function Quote-Argument([string]$Value) {
 if($Value.Contains('"') -or $Value.Contains([char]0) -or $Value.Contains("`r") -or $Value.Contains("`n")){Refuse 'INVALID_ARGUMENT'}
 # All accepted path arguments refer to files/directories without a trailing slash.
 return '"'+$Value.TrimEnd('\')+'"'
}
function Assert-SnapmakerPeVersion($Metadata,[string]$SelectedVersion) {
 # A refreshed executable hash must not validate a stale cached release label.
 # Only whitespace is normalized; suffixes/build components are not equivalent.
 foreach($name in @('ProductVersion','FileVersion')){
  $field=$Metadata.PSObject.Properties[$name]
  if($null -eq $field -or $field.Value -isnot [string] -or
     $field.Value.Trim() -cne $SelectedVersion){Refuse 'EXECUTABLE_VERSION_CHANGED'}
 }
}
function Validate-Request($Request) {
 if($Request.schema -cne $Schema -or $Request.attempt_id -notmatch '^[a-f0-9]{32}$'){Refuse 'INVALID_REQUEST'}
 if($Request.host -ine [Environment]::MachineName){Refuse 'WRONG_HOST'}
 if($Request.action -notin @('launch','snapshot','close_owned','select_all','undo','redo','delete_selected','clone_selected','save_as','plugins_dialog','clone_all_save_copy','undo_save_copy','redo_save_copy','snap_setup_step')){Refuse 'UNSUPPORTED_ACTION'}
 if($Request.idle_seconds_required -ne $IdleGateSeconds){Refuse 'IDLE_GATE_CHANGED'}
 if($Request.max_nodes -lt 1 -or $Request.max_nodes -gt 500 -or $Request.max_depth -lt 1 -or $Request.max_depth -gt 12){Refuse 'TREE_LIMITS'}
 if($Request.screenshot -isnot [bool]){Refuse 'SCREENSHOT_TYPE'}
 $null=Check-Contained $RequestPath $Request.workspace
 if((Split-Path -Leaf $AttemptRoot) -cne $Request.attempt_id){Refuse 'ATTEMPT_PATH_MISMATCH'}
 $names=@{'bambu-studio.exe'='bambu';'orca-slicer.exe'='orca';'snapmaker-orca.exe'='snapmaker'}
 $exe=[IO.Path]::GetFileName([string]$Request.target.path).ToLowerInvariant()
 if(-not $names.ContainsKey($exe) -or $names[$exe] -cne $Request.target.brand){Refuse 'EXECUTABLE_NOT_ALLOWED'}
 if([IO.Path]::GetDirectoryName([string]$Request.target.path) -ine $Request.target.installation_root){Refuse 'INSTALLATION_MISMATCH'}
 if((Digest $Request.target.path) -cne $Request.target.sha256){Refuse 'EXECUTABLE_CHANGED'}
 $version=(Get-Item -LiteralPath $Request.target.path).VersionInfo
 $recipes=@{
  'bambu'=@{version='02.09.02.62';config='BambuStudio.conf';original='bambu-studio.exe';product='BambuStudio'}
  'orca'=@{version='2.5.2';config='OrcaSlicer.conf';original='';product=''}
  # 2.4.2 e8f1aa06d688 keeps GUI_Init/AppConfig isolation; preserve Connect preference below.
  'snapmaker'=@{version=@('2.4.1','2.4.2');config='Snapmaker_Orca.conf';original='Snapmaker_Orca.exe';product='Snapmaker Orca'}
 }
 $recipe=$recipes[[string]$Request.target.brand]
 # Orca's actual PE lacks these two metadata fields; its discovered path/hash remain pinned.
 if($version.OriginalFilename -ine $recipe.original -or $version.ProductName -ine $recipe.product){Refuse 'EXECUTABLE_METADATA_CHANGED'}
 if($Request.target.version -notin @($recipe.version)){Refuse 'SOURCE_MAP_VERSION_UNPROVEN'}
 if($Request.target.brand -ceq 'snapmaker'){Assert-SnapmakerPeVersion $version ([string]$Request.target.version)}
 if($Request.action -in @('clone_selected','clone_all_save_copy')){
  if(($Request.count -isnot [int] -and $Request.count -isnot [long]) -or $Request.count -lt 1 -or $Request.count -gt 1000){Refuse 'CLONE_COUNT'}
 } elseif($Request.PSObject.Properties.Name -contains 'count'){Refuse 'UNEXPECTED_COUNT'}
 if($Request.action -in @('save_as','clone_all_save_copy','undo_save_copy','redo_save_copy')){
  $null=Check-Contained $Request.output_path $Request.workspace
  if([IO.Path]::GetExtension([string]$Request.output_path) -ine '.3mf' -or
     (Test-Path -LiteralPath $Request.output_path) -or
     -not (Test-Path -LiteralPath (Split-Path -Parent $Request.output_path) -PathType Container)){Refuse 'NEW_3MF_PATH_REQUIRED'}
 } elseif($Request.PSObject.Properties.Name -contains 'output_path'){Refuse 'UNEXPECTED_OUTPUT_PATH'}
 if($Request.action -eq 'plugins_dialog' -and $Request.target.brand -ne 'orca'){Refuse 'PLUGINS_MENU_UNSUPPORTED'}
 if($Request.action -eq 'snap_setup_step'){
  if($Request.target.brand -cne 'snapmaker' -or $Request.setup_step -notin @('get_started','region_next','skip_telemetry','printer_next','filament_finish')){Refuse 'SNAP_SETUP_STEP_UNSUPPORTED'}
 } elseif($Request.PSObject.Properties.Name -contains 'setup_step'){Refuse 'UNEXPECTED_SETUP_STEP'}
 if($Request.PSObject.Properties.Name -contains 'resume_clone'){
  if($Request.action -cne 'clone_all_save_copy'){Refuse 'UNEXPECTED_CLONE_RESUME'}
  foreach($path in @($Request.resume_clone.path,$Request.resume_clone.request_path,$Request.resume_clone.baseline_artifact.path)){$null=Check-Contained $path $Request.workspace}
  if((Digest $Request.resume_clone.path) -cne $Request.resume_clone.sha256 -or
     (Digest $Request.resume_clone.request_path) -cne $Request.resume_clone.request_sha256 -or
     (Digest $Request.resume_clone.baseline_artifact.path) -cne $Request.resume_clone.baseline_artifact.sha256){Refuse 'CLONE_RESUME_EVIDENCE_CHANGED'}
  $prior=Get-Content -LiteralPath $Request.resume_clone.path -Raw | ConvertFrom-Json
  $priorRequest=Get-Content -LiteralPath $Request.resume_clone.request_path -Raw | ConvertFrom-Json
  $last=$prior.action_details.steps[-1]
  if($prior.status -cne 'failed' -or $prior.failure -cne 'REFUSED_CLONE_COUNT_FIELD_NOT_UNIQUE' -or
     $prior.request_sha256 -cne $Request.resume_clone.request_sha256 -or $priorRequest.action -cne 'clone_all_save_copy' -or
     $priorRequest.binding.path -cne $Request.binding.path -or $priorRequest.binding.sha256 -cne $Request.binding.sha256 -or
     $priorRequest.count -ne $Request.count -or $priorRequest.output_path -cne $Request.output_path -or
     $last.action -cne 'clone_selected' -or -not $last.action_details.leaf_dispatched -or
     $null -ne $last.action_details.value_readback -or @($last.action_details.steps).Count -ne 0){Refuse 'CLONE_RESUME_PHASE_UNPROVEN'}
 }
 if($Request.action -eq 'launch'){
  if($Request.diagnostic_webview_accessibility -isnot [bool]){Refuse 'WEBVIEW_DIAGNOSTIC_TYPE'}
  if($Request.diagnostic_webview_accessibility -and ($Request.target.brand -cne 'orca' -or $Request.target.version -cne '2.5.2')){Refuse 'WEBVIEW_DIAGNOSTIC_VERSION'}
  if($Request.target.version -notin @($recipe.version)){Refuse 'ISOLATED_LAUNCH_UNPROVEN'}
  $null=Check-Contained $Request.data_directory $Request.workspace
  $null=Check-Contained $Request.configuration.path $Request.data_directory
  if([IO.Path]::GetFileName([string]$Request.configuration.path) -cne $recipe.config){Refuse 'CONFIGURATION_NAME_MISMATCH'}
  if((Digest $Request.configuration.path) -cne $Request.configuration.sha256){Refuse 'CONFIGURATION_CHANGED'}
  $configText=Get-Content -LiteralPath $Request.configuration.path -Raw
  $lastBrace=$configText.LastIndexOf('}')
  if($lastBrace -lt 0){Refuse 'CONFIGURATION_INVALID'}
  $config=$configText.Substring(0,$lastBrace+1) | ConvertFrom-Json
  foreach($key in @('single_instance','associate_3mf','associate_stl','associate_step','associate_gcode','sync_system_preset','sync_user_preset')){
   if($config.app.$key -isnot [bool] -or $config.app.$key -ne $false){Refuse 'ISOLATED_CONFIGURATION_REQUIRED'}
  }
  if($Request.target.brand -ceq 'snapmaker' -and $Request.target.version -ceq '2.4.2'){
   if($config.app.PSObject.Properties.Name -notcontains 'enable_model_station' -or
      $config.app.enable_model_station -isnot [bool]){Refuse 'OBSERVED_CONNECT_PREFERENCE_REQUIRED'}
  }
  if($null -ne $Request.input){
   $null=Check-Contained $Request.input.path $Request.workspace
   if([IO.Path]::GetExtension([string]$Request.input.path) -notin @('.3mf','.stl','.obj')){Refuse 'INPUT_TYPE'}
   if((Digest $Request.input.path) -cne $Request.input.sha256){Refuse 'INPUT_CHANGED'}
  }
 } else {
  $null=Check-Contained $Request.binding.path $Request.workspace
  if((Digest $Request.binding.path) -cne $Request.binding.sha256){Refuse 'BINDING_CHANGED'}
 }
 if($Request.action -eq 'close_owned'){
  if($Request.discard_owned_fixture -isnot [bool]){Refuse 'DISCARD_FIXTURE_TYPE'}
  if($Request.discard_owned_fixture){
   if($Request.target.brand -cne 'orca' -or $Request.target.version -cne '2.5.2'){Refuse 'DISCARD_FIXTURE_VERSION'}
   $null=Check-Contained $Request.fixture.path $Request.workspace
   if([IO.Path]::GetExtension([string]$Request.fixture.path) -ine '.stl' -or
      $Request.fixture.path -cne $Request.binding.identity.input.path -or
      $Request.fixture.sha256 -cne $Request.binding.identity.input.sha256 -or
      (Digest $Request.fixture.path) -cne $Request.fixture.sha256){Refuse 'ORIGINAL_FIXTURE_CHANGED'}
  }
 } elseif($Request.PSObject.Properties.Name -contains 'discard_owned_fixture' -or $Request.PSObject.Properties.Name -contains 'fixture'){Refuse 'UNEXPECTED_FIXTURE_DISCARD'}
}
function Assert-Owned($Binding,$Context) {
 if($Binding.schema -cne $Schema -or $Binding.target_id -cne $Request.target.id -or
    $Binding.executable_path -ine $Request.target.path -or $Binding.executable_sha256 -cne $Request.target.sha256 -or
    $Binding.session -ne $Context.console.session -or $Binding.owner_sid -cne $Context.console.sid){Refuse 'BINDING_IDENTITY_MISMATCH'}
 $process=Get-Process -Id ([int]$Binding.pid) -ErrorAction Stop
 if($process.StartTime.ToUniversalTime().Ticks -ne [long]$Binding.start_time_utc_ticks -or
    $process.SessionId -ne $Binding.session -or $process.Path -ine $Binding.executable_path){Refuse 'PID_REUSED_OR_PROCESS_CHANGED'}
 $cim=Get-CimInstance Win32_Process -Filter ('ProcessId='+[int]$Binding.pid)
 $owner=Invoke-CimMethod -InputObject $cim -MethodName GetOwnerSid
 if($owner.ReturnValue -ne 0 -or $owner.Sid -cne $Binding.owner_sid){Refuse 'PROCESS_OWNER_CHANGED'}
 $arguments=[UniversalSlicerWindowsNative]::Arguments([string]$cim.CommandLine)
 if($arguments.Count -ne ($Binding.launch_arguments.Count+1)){Refuse 'PROCESS_ARGUMENTS_CHANGED'}
 for($i=0;$i -lt $Binding.launch_arguments.Count;$i++){
  if($arguments[$i+1] -cne $Binding.launch_arguments[$i]){Refuse 'PROCESS_ARGUMENTS_CHANGED'}
 }
 if($Binding.launch_arguments[0] -cne '--datadir' -or $Binding.launch_arguments[1] -cne $Binding.data_directory){Refuse 'PROCESS_DATADIR_MISMATCH'}
 return $process
}
function Embedded-WebViewProcess($Binding,[int]$ProcessId) {
 if($script:WebViewProcesses.ContainsKey($ProcessId)){return $script:WebViewProcesses[$ProcessId]}
 $chain=New-Object 'System.Collections.Generic.List[object]';$current=$ProcessId
 for($depth=0;$depth -lt 6;$depth++){
  if($current -eq $Binding.pid){
   $bound=[ordered]@{pid=$ProcessId;ancestor_pid=$Binding.pid;chain=$chain.ToArray()}
   $script:WebViewProcesses[$ProcessId]=$bound;return $bound
  }
  try {
   Trace-Observation 'webview_process_identity_requested' @{pid=$current;depth=$depth}
   $process=Get-Process -Id $current -ErrorAction Stop
   $cim=Get-CimInstance Win32_Process -Filter ('ProcessId='+$current) -ErrorAction Stop
   $owner=Invoke-CimMethod -InputObject $cim -MethodName GetOwnerSid -ErrorAction Stop
   if($process.ProcessName -ine 'msedgewebview2' -or $cim.Name -ine 'msedgewebview2.exe' -or
      $process.SessionId -ne $Binding.session -or $owner.ReturnValue -ne 0 -or $owner.Sid -cne $Binding.owner_sid -or
      $process.StartTime.ToUniversalTime().Ticks -lt [long]$Binding.start_time_utc_ticks){return $null}
   $chain.Add([ordered]@{pid=$current;parent_pid=[int]$cim.ParentProcessId;start_time_utc_ticks=$process.StartTime.ToUniversalTime().Ticks;
    executable_path=$process.Path;session=$process.SessionId;owner_sid=$owner.Sid})
   $current=[int]$cim.ParentProcessId
   Trace-Observation 'webview_process_identity_completed' @{parent_pid=$current;depth=$depth}
  } catch {return $null}
 }
 return $null
}
function WebView-RootValid($Binding,[long]$Root,[long]$Window) {
 $owner=[uint32]0
 $null=[UniversalSlicerWindowsNative]::GetWindowThreadProcessId([IntPtr]$Root,[ref]$owner)
 return ($owner -eq $Binding.pid -and [UniversalSlicerWindowsNative]::IsChild([IntPtr]$Window,[IntPtr]$Root))
}
function Rectangle-Observation($Rectangle) {
 $values=@([double]$Rectangle.X,[double]$Rectangle.Y,[double]$Rectangle.Width,[double]$Rectangle.Height)
 if($Rectangle.IsEmpty){return @{value=$null;available=$false;reason='UIA_Rect_Empty'}}
 foreach($value in $values){
  if([double]::IsNaN($value) -or [double]::IsInfinity($value)){return @{value=$null;available=$false;reason='UIA_nonfinite_bounds'}}
 }
 if($Rectangle.Width -le 0 -or $Rectangle.Height -le 0){return @{value=$null;available=$false;reason='UIA_empty_bounds'}}
 return @{value=$values;available=$true;reason=$null}
}
function Snapshot-Tree($Binding) {
 Trace-Observation 'snapshot_started' @{pid=$Binding.pid;apartment=[Threading.Thread]::CurrentThread.GetApartmentState().ToString()}
 Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes -ErrorAction Stop
 $script:ObservedElements=@{}
 $script:WebViewProcesses=@{}
 $rows=New-Object 'System.Collections.Generic.List[object]'
 $windows=New-Object 'System.Collections.Generic.List[object]'
 $queue=New-Object Collections.Queue
 foreach($handle in [UniversalSlicerWindowsNative]::OwnedWindows([int]$Binding.pid)){
  Trace-Observation 'owned_window_element_requested' @{handle=$handle.ToInt64()}
  $element=[System.Windows.Automation.AutomationElement]::FromHandle($handle)
  if($element.Current.ProcessId -ne $Binding.pid){Refuse 'WINDOW_PID_MISMATCH'}
  $windows.Add([ordered]@{handle=$handle.ToInt64();name=[string]$element.Current.Name})
  $queue.Enqueue(@{element=$element;depth=0;parent=-1;window=$handle.ToInt64();webview=0})
 }
 if($windows.Count -eq 0){Refuse 'OWNED_WINDOW_NOT_READY'}
 $watch=[Diagnostics.Stopwatch]::StartNew()
 $controlWalker=[System.Windows.Automation.TreeWalker]::ControlViewWalker
 $rawWalker=[System.Windows.Automation.TreeWalker]::RawViewWalker
 $foreign=New-Object 'System.Collections.Generic.List[object]'
 $errors=0;$depthLimitReached=$false;$nodeLimitReached=$false;$webviewClipped=0
 while($queue.Count -gt 0 -and $rows.Count -lt $Request.max_nodes -and $watch.Elapsed.TotalSeconds -lt 12){
  $item=$queue.Dequeue();$element=$item.element
  try {
   Trace-Observation 'node_properties_requested' @{index=$rows.Count;parent=$item.parent;depth=$item.depth;window=$item.window;webview=$item.webview}
   $current=$element.Current
   if($current.ProcessId -ne $Binding.pid){
    if($item.webview -eq 0 -or -not (WebView-RootValid $Binding $item.webview $item.window) -or
       $null -eq (Embedded-WebViewProcess $Binding $current.ProcessId)){
     if($foreign.Count -lt 32){$foreign.Add([ordered]@{process_id=$current.ProcessId;name=[string]$current.Name;
      class_name=[string]$current.ClassName;parent=$item.parent;window_handle=$item.window;reason='no_verified_owned_webview_ancestry'})}
     continue
    }
   }
   if($current.ProcessId -eq $Binding.pid -and $current.Name -ceq 'wxWebView' -and $current.NativeWindowHandle -gt 0 -and
      (WebView-RootValid $Binding $current.NativeWindowHandle $item.window)){$item.webview=[long]$current.NativeWindowHandle}
   Trace-Observation 'node_patterns_requested' @{index=$rows.Count;pid=$current.ProcessId;webview=$item.webview}
   $rectangle=$current.BoundingRectangle;$rectangleObservation=Rectangle-Observation $rectangle
   $patterns=@($element.GetSupportedPatterns() | ForEach-Object {$_.ProgrammaticName})
   $toggleState=$null
   if($patterns -contains 'TogglePatternIdentifiers.Pattern'){$toggleState=[string]$element.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Current.ToggleState}
   $name=[string]$current.Name;if($name.Length -gt 256){$name=$name.Substring(0,256)}
   $index=$rows.Count
   $script:ObservedElements[$index]=$element
   $nativeObservation=$null
   if($current.NativeWindowHandle -gt 0){$nativeObservation=[UniversalSlicerWindowsNative]::ObserveNativeControl([IntPtr]([long]$item.window),[IntPtr]([long]$current.NativeWindowHandle))}
   $rows.Add([ordered]@{index=$index;parent=$item.parent;depth=$item.depth;window_handle=$item.window
    parent_relation=$(if($item.ContainsKey('native_descendant_jump')){'verified_native_descendant'}else{'UIA_child'});process_id=$current.ProcessId;name=$name;automation_id=[string]$current.AutomationId
    class_name=[string]$current.ClassName;control_type=$current.ControlType.ProgrammaticName
    native_handle=$current.NativeWindowHandle;enabled=$current.IsEnabled;offscreen=$current.IsOffscreen;webview_root=$item.webview
    keyboard_focusable=$current.IsKeyboardFocusable;has_keyboard_focus=$current.HasKeyboardFocus
    bounds=$rectangleObservation.value;bounds_available=$rectangleObservation.available;bounds_unavailable_reason=$rectangleObservation.reason;patterns=$patterns;toggle_state=$toggleState;native_observation=$nativeObservation})
   if($current.ProcessId -eq $Binding.pid -and $current.Name -ceq 'wxWebView' -and $item.webview -gt 0 -and $item.depth -lt $Request.max_depth){
    # Enumerate actual native descendants of this verified WebView. Starting at
    # its observed render HWND skips slow Chromium decoration proxies; HTML
    # children still use normal UIA and the same process-ancestry checks.
    $renderHosts=@([UniversalSlicerWindowsNative]::ObservedWebViewRenderHosts(
      [IntPtr]([long]$item.window),[IntPtr]([long]$item.webview),[int]$Binding.pid))
    $jumped=0
    foreach($render in $renderHosts){
     if(($queue.Count+$rows.Count) -ge $Request.max_nodes){$nodeLimitReached=$true;break}
     if($render.process_id -ne $Binding.pid -and $null -eq (Embedded-WebViewProcess $Binding ([int]$render.process_id))){continue}
     Trace-Observation 'observed_webview_render_host_requested' @{native=$render;webview=$item.webview}
     $renderElement=[System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]([long]$render.handle))
     if($renderElement.Current.NativeWindowHandle -ne $render.handle -or $renderElement.Current.ProcessId -ne $render.process_id){Refuse 'WEBVIEW_RENDER_HANDLE_CHANGED'}
     $queue.Enqueue(@{element=$renderElement;depth=($item.depth+1);parent=$index;window=$item.window;webview=$item.webview;native_descendant_jump=$true})
     $jumped++
    }
    if($jumped -gt 0){$rows[$index].native_render_descendant_handles=@($renderHosts | ForEach-Object {$_.handle});continue}
   }
   if($item.depth -ge $Request.max_depth){$depthLimitReached=$true}
   if($item.depth -lt $Request.max_depth){
    $walker=if($item.webview -gt 0){$rawWalker}else{$controlWalker}
    Trace-Observation 'first_child_requested' @{index=$index;webview=$item.webview;name=$name}
    $child=$walker.GetFirstChild($element);$siblings=0
    while($null -ne $child -and $siblings -lt $Request.max_nodes -and ($queue.Count+$rows.Count) -lt $Request.max_nodes -and $watch.Elapsed.TotalSeconds -lt 12){
     $include=$true
     if($item.webview -gt 0){
      $clip=New-Object UniversalSlicerWindowsNative+RECT
      if(-not [UniversalSlicerWindowsNative]::GetWindowRect([IntPtr]([long]$item.webview),[ref]$clip)){Refuse 'WEBVIEW_CLIP_UNAVAILABLE'}
      $childBounds=$child.Current.BoundingRectangle
      $include=($childBounds.Width -gt 0 -and $childBounds.Height -gt 0 -and
       $childBounds.X -lt $clip.Right -and $childBounds.Y -lt $clip.Bottom -and
       $childBounds.Right -gt $clip.Left -and $childBounds.Bottom -gt $clip.Top)
     }
     if($include){$queue.Enqueue(@{element=$child;depth=($item.depth+1);parent=$index;window=$item.window;webview=$item.webview})}
     else {$webviewClipped++}
     $siblings++
     if($item.webview -gt 0){Trace-Observation 'next_webview_sibling_requested' @{parent=$index;sibling=$siblings;webview=$item.webview}}
     $child=$walker.GetNextSibling($child)
    }
    if($null -ne $child -and ($siblings -ge $Request.max_nodes -or ($queue.Count+$rows.Count) -ge $Request.max_nodes)){$nodeLimitReached=$true}
   }
  } catch {$errors++}
 }
 Trace-Observation 'snapshot_completed' @{nodes=$rows.Count;seconds=$watch.Elapsed.TotalSeconds;errors=$errors}
 if($rows.Count -eq 0){Refuse 'UIA_TREE_UNAVAILABLE'}
 return [ordered]@{scope='owned_pid_and_verified_embedded_webview_only';windows=$windows.ToArray();nodes=$rows.ToArray()
  embedded_webview_processes=@($script:WebViewProcesses.Values);foreign_nodes_not_traversed=$foreign.ToArray()
  native_menus=@([UniversalSlicerWindowsNative]::MenuObservations([int]$Binding.pid))
  webview_outside_viewport_omitted=$webviewClipped;webview_scope='visible viewport descendants; off-viewport catalog rows omitted'
  native_menu_note='Read-only enumeration; custom toolbar popup IDs may not be exposed by GetMenu.'
  max_nodes=$Request.max_nodes;max_depth=$Request.max_depth;truncated=($queue.Count -gt 0 -or $nodeLimitReached)
  node_limit_reached=$nodeLimitReached;depth_limit_reached=$depthLimitReached;unavailable_elements=$errors;elapsed_seconds=$watch.Elapsed.TotalSeconds}
}
function Capture-Owned($Binding,[long]$Handle) {
 if($Request.action -ne 'snapshot'){Check-Idle}
 $owner=[uint32]0
 $null=[UniversalSlicerWindowsNative]::GetWindowThreadProcessId([IntPtr]$Handle,[ref]$owner)
 if($owner -ne $Binding.pid){Refuse 'CAPTURE_WINDOW_CHANGED'}
 $rect=New-Object UniversalSlicerWindowsNative+RECT
 if(-not [UniversalSlicerWindowsNative]::GetWindowRect([IntPtr]$Handle,[ref]$rect)){Refuse 'CAPTURE_BOUNDS'}
 $width=$rect.Right-$rect.Left;$height=$rect.Bottom-$rect.Top
 if($width -lt 1 -or $height -lt 1 -or $width -gt 8192 -or $height -gt 8192){Refuse 'CAPTURE_SIZE'}
 Add-Type -AssemblyName System.Drawing
 $bitmap=New-Object Drawing.Bitmap($width,$height)
 $graphics=[Drawing.Graphics]::FromImage($bitmap)
 try {
  $dc=$graphics.GetHdc()
  try {$printed=[UniversalSlicerWindowsNative]::PrintWindow([IntPtr]$Handle,$dc,2)} finally {$graphics.ReleaseHdc($dc)}
  if(-not $printed){Refuse 'PRINTWINDOW_FAILED'}
  $destination=Join-Path $AttemptRoot 'owned-window.png'
  $bitmap.Save($destination,[Drawing.Imaging.ImageFormat]::Png)
  return [ordered]@{path=$destination;sha256=(Digest $destination);window_handle=$Handle;process_id=$Binding.pid
   width=$width;height=$height;method='PrintWindow_owned_window';render_quality_verified=$false}
 } finally {$graphics.Dispose();$bitmap.Dispose()}
}
function Caption([string]$Value) {
 $caption=($Value -split "`t",2)[0].Replace('&','').Trim()
 return (($caption -replace '(\.\.\.|\u2026|:)+$','').Trim()).ToLowerInvariant()
}
function Menu-Spec([string]$Action,[string]$Brand,[string]$Version='') {
 # Actual release MainFrame.cpp captions. wxID_ANY values are deliberately not stored.
 # Bambu 23a33758933e712c6041e1f8f135f7d6b50004aa; Orca f92a7c065c5718b8ef1baac1cd704df2911238f4;
 # Snapmaker 2.4.1 bac6fd5c1e1c23ddf057cf6471ba4ed7ed621c4c; 2.4.2 e8f1aa06d6881c87083fcb79c674479dae22b6a7.
 # Windows uses custom BBLTopbar; current native observation is still required.
 $names=@{select_all='Select all';undo='Undo';redo='Redo';delete_selected='Delete selected';
  clone_selected='Clone selected';save_as='Save Project as';plugins_dialog='Plugins'}
 if(-not $names.ContainsKey($Action)){Refuse 'MENU_ACTION_UNSUPPORTED'}
 if($Action -eq 'plugins_dialog' -and $Brand -ne 'orca'){Refuse 'PLUGINS_MENU_UNSUPPORTED'}
 $parent='Edit';if($Action -eq 'save_as'){$parent='File'};if($Action -eq 'plugins_dialog'){$parent=$null}
 $source=@{bambu='23a33758933e712c6041e1f8f135f7d6b50004aa';orca='f92a7c065c5718b8ef1baac1cd704df2911238f4';snapmaker='bac6fd5c1e1c23ddf057cf6471ba4ed7ed621c4c'}[$Brand]
 if($Brand -ceq 'snapmaker' -and $Version -ceq '2.4.2'){$source='e8f1aa06d6881c87083fcb79c674479dae22b6a7'}
 return [ordered]@{caption=$names[$Action];parent_caption=$parent;dispatch='observed_UIA_pattern';source_commit=$source}
}
function Toolbar-Child($Tree,$Node) {
 $parent=[int]$Node.parent
 while($parent -ge 0){
  $ancestor=$Tree.nodes[$parent]
  if($ancestor.control_type -eq 'ControlType.ToolBar'){return $true}
  $parent=[int]$ancestor.parent
 }
 return $false
}
function Find-MenuNode($Tree,[string]$Name,[bool]$AllowToolbarButton=$false) {
 $matches=@($Tree.nodes | Where-Object {
  (Caption $_.name) -ceq (Caption $Name) -and $_.enabled -and -not $_.offscreen -and
   ($_.control_type -eq 'ControlType.MenuItem' -or
    ($AllowToolbarButton -and $_.control_type -eq 'ControlType.Button' -and (Toolbar-Child $Tree $_)))
 })
 if($matches.Count -gt 1){Refuse 'MENU_ENTRY_AMBIGUOUS'}
 if($matches.Count -eq 1){return $matches[0]}
 return $null
}
function Observed-Element($Binding,$Node) {
 if(-not $script:ObservedElements.ContainsKey([int]$Node.index)){Refuse 'OBSERVATION_EXPIRED'}
 $element=$script:ObservedElements[[int]$Node.index]
 $current=$element.Current
 $owned=($current.ProcessId -eq $Binding.pid)
 if(-not $owned -and $current.ProcessId -eq $Node.process_id -and $Node.webview_root -gt 0 -and
    (WebView-RootValid $Binding $Node.webview_root $Node.window_handle) -and $script:WebViewProcesses.ContainsKey([int]$current.ProcessId)){
  $proved=$script:WebViewProcesses[[int]$current.ProcessId]
  $owned=$true
  foreach($item in $proved.chain){
   $process=Get-Process -Id ([int]$item.pid) -ErrorAction Stop
   if($process.StartTime.ToUniversalTime().Ticks -ne [long]$item.start_time_utc_ticks -or
      $process.SessionId -ne $Binding.session -or $process.Path -ine $item.executable_path){$owned=$false;break}
  }
 }
 if(-not $owned -or $current.Name -cne $Node.name -or
    $current.ControlType.ProgrammaticName -cne $Node.control_type -or
    -not $current.IsEnabled -or $current.IsOffscreen){Refuse 'OBSERVED_CONTROL_CHANGED'}
 return $element
}
function Invoke-Observed($Binding,$Context,$Node,[bool]$Expand,$Details) {
 Trace-Observation 'invoke_identity_requested' @{name=$Node.name;index=$Node.index}
 $null=Assert-Owned $Binding $Context;Check-Idle
 Trace-Observation 'invoke_element_requested' @{name=$Node.name;index=$Node.index}
 $element=Observed-Element $Binding $Node
 Trace-Observation 'invoke_patterns_requested' @{name=$Node.name;index=$Node.index}
 $available=@($element.GetSupportedPatterns() | ForEach-Object {$_.ProgrammaticName})
 if($Expand -and $available -contains 'ExpandCollapsePatternIdentifiers.Pattern'){
  $method='ExpandCollapsePattern.Expand'
 } elseif($available -contains 'InvokePatternIdentifiers.Pattern'){$method='InvokePattern.Invoke'}
 else {Refuse 'OBSERVED_CONTROL_HAS_NO_ALLOWED_PATTERN'}
 $step=[ordered]@{name=$Node.name;control_type=$Node.control_type;window_handle=$Node.window_handle;
  runtime_id=@($element.GetRuntimeId());method=$method;phase='requested'}
 $Details.steps.Add($step)
 $script:UiStepSequence++;$stepId=$script:UiStepSequence
 Write-Record (Join-Path $AttemptRoot ('ui-step-'+$stepId+'-requested.json')) @{
  request_sha256=$RequestSha256;source_sha256=$SourceSha256;action=$Request.action;step=$step}
 Trace-Observation 'invoke_dispatch_requested' @{name=$Node.name;method=$method;index=$Node.index}
 if($Expand -and $method -eq 'ExpandCollapsePattern.Expand'){
  $element.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand()
 } else {$element.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()}
 $step.phase='dispatched'
 Write-Record (Join-Path $AttemptRoot ('ui-step-'+$stepId+'-dispatched.json')) @{
  request_sha256=$RequestSha256;source_sha256=$SourceSha256;action=$Request.action;step=$step}
}
function Wait-Dialog($Binding,$Context,[long[]]$OldHandles,[string]$Title) {
 $deadline=[DateTime]::UtcNow.AddSeconds(8)
 do {
  $null=Assert-Owned $Binding $Context;Check-Idle
  $tree=Snapshot-Tree $Binding
  $dialogs=@($tree.windows | Where-Object {($_.handle -notin $OldHandles) -and (Caption $_.name) -ceq (Caption $Title)})
  if($dialogs.Count -gt 1){Refuse 'ACTION_DIALOG_AMBIGUOUS'}
  if($dialogs.Count -eq 1){return @{tree=$tree;window=$dialogs[0]}}
  Start-Sleep -Milliseconds 150
 } while([DateTime]::UtcNow -lt $deadline)
 Refuse 'ACTION_DIALOG_NOT_OBSERVED'
}
function Set-ObservedValue($Binding,$Context,$Node,[string]$Value,$Details) {
 Trace-Observation 'set_value_identity_requested' @{name=$Node.name;index=$Node.index}
 $null=Assert-Owned $Binding $Context;Check-Idle
 Trace-Observation 'set_value_element_requested' @{name=$Node.name;index=$Node.index}
 $element=Observed-Element $Binding $Node
 Trace-Observation 'set_value_patterns_requested' @{name=$Node.name;index=$Node.index}
 $available=@($element.GetSupportedPatterns() | ForEach-Object {$_.ProgrammaticName})
 if($available -contains 'ValuePatternIdentifiers.Pattern'){
  $pattern=$element.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
  if($pattern.Current.IsReadOnly){Refuse 'DIALOG_FIELD_READ_ONLY'}
  Trace-Observation 'set_value_dispatch_requested' @{name=$Node.name;index=$Node.index}
  $pattern.SetValue($Value)
  Trace-Observation 'set_value_readback_requested' @{name=$Node.name;index=$Node.index}
  if($pattern.Current.Value -cne $Value){Refuse 'DIALOG_VALUE_READBACK_MISMATCH'}
  $method='ValuePattern.SetValue'
 } elseif($Request.action -in @('clone_selected','clone_all_save_copy') -and $available -contains 'RangeValuePatternIdentifiers.Pattern'){
  $pattern=$element.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern)
  $number=[double]::Parse($Value,[Globalization.CultureInfo]::InvariantCulture)
  if($pattern.Current.IsReadOnly -or $number -lt $pattern.Current.Minimum -or $number -gt $pattern.Current.Maximum){Refuse 'DIALOG_RANGE'}
  $pattern.SetValue($number)
  if($pattern.Current.Value -ne $number){Refuse 'DIALOG_VALUE_READBACK_MISMATCH'}
  $method='RangeValuePattern.SetValue'
 } else {Refuse 'DIALOG_FIELD_PATTERN_UNAVAILABLE'}
 $Details.value_readback=[ordered]@{name=$Node.name;control_type=$Node.control_type;window_handle=$Node.window_handle;method=$method;value=$Value}
}
function Dialog-Button($Tree,[long]$Handle,[string]$Name) {
 $buttons=@($Tree.nodes | Where-Object {$_.window_handle -eq $Handle -and $_.control_type -eq 'ControlType.Button' -and
  (Caption $_.name) -ceq (Caption $Name) -and $_.enabled -and -not $_.offscreen})
 if($buttons.Count -ne 1){Refuse 'DIALOG_BUTTON_NOT_UNIQUE'}
 return $buttons[0]
}
function Clone-Dialog($Binding,$Context,$Dialog,$Details) {
 $tree=$Dialog.tree;$handle=$Dialog.window.handle
 $fields=@($tree.nodes | Where-Object {$_.window_handle -eq $handle -and $_.control_type -eq 'ControlType.Edit' -and
  $_.enabled -and -not $_.offscreen -and $_.patterns -contains 'ValuePatternIdentifiers.Pattern'})
 if($fields.Count -eq 0){
  $fields=@($tree.nodes | Where-Object {$_.window_handle -eq $handle -and $_.control_type -eq 'ControlType.Spinner' -and
   $_.enabled -and -not $_.offscreen -and $_.patterns -contains 'RangeValuePatternIdentifiers.Pattern'})
 }
 if($fields.Count -eq 0 -and $Request.target.brand -ceq 'bambu' -and $Dialog.window.name -ceq 'Number of copies:'){
  $fields=@($tree.nodes | Where-Object {$_.window_handle -eq $handle -and $_.class_name -ceq 'Edit' -and
   $_.native_handle -gt 0 -and $_.enabled -and -not $_.offscreen})
 }
 if($fields.Count -ne 1){Refuse 'CLONE_COUNT_FIELD_NOT_UNIQUE'}
 $Details.dialog=[ordered]@{handle=$handle;title=$Dialog.window.name;auto_arrange_observed=$null}
 foreach($node in @($tree.nodes | Where-Object {$_.window_handle -eq $handle -and $_.control_type -eq 'ControlType.CheckBox' -and
  (Caption $_.name) -ceq 'auto arrange plate after cloning'})){
  $control=Observed-Element $Binding $node
  if($node.patterns -contains 'TogglePatternIdentifiers.Pattern'){
   $Details.dialog.auto_arrange_observed=[string]$control.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Current.ToggleState
  }
 }
 if($fields[0].patterns -contains 'ValuePatternIdentifiers.Pattern' -or $fields[0].patterns -contains 'RangeValuePatternIdentifiers.Pattern'){
  Set-ObservedValue $Binding $Context $fields[0] ([string]$Request.count) $Details
  $Details.leaf_dispatch_started=$true
  Invoke-Observed $Binding $Context (Dialog-Button $tree $handle 'OK') $false $Details
 } else {
  $null=Assert-Owned $Binding $Context;Check-Idle
  $field=$fields[0];$null=Observed-Element $Binding $field
  $step=[ordered]@{name='Number of copies';method='WM_SETTEXT_then_WM_GETTEXT';phase='requested';edit_handle=$field.native_handle;value=$Request.count}
  $Details.steps.Add($step)
  Write-Record (Join-Path $AttemptRoot 'clone-count-requested.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;step=$step}
  $actual=[UniversalSlicerWindowsNative]::SetObservedCloneCount([IntPtr]([long]$handle),[IntPtr]([long]$field.native_handle),[int]$Binding.pid,[int]$Request.count)
  $step.phase='completed';$Details.value_readback=@{method=$step.method;value=$actual;native_handle=$field.native_handle}
  $buttons=@($tree.nodes | Where-Object {$_.window_handle -eq $handle -and $_.class_name -ceq 'Button' -and
   (Caption $_.name) -ceq 'ok' -and $_.native_handle -gt 0 -and $_.enabled -and -not $_.offscreen})
  if($buttons.Count -ne 1){Refuse 'CLONE_NATIVE_OK_NOT_UNIQUE'}
  $button=$buttons[0];$null=Observed-Element $Binding $button
  $null=Assert-Owned $Binding $Context;Check-Idle
  $click=[ordered]@{name='OK';method='BM_CLICK_observed_clone_OK';native_handle=$button.native_handle;phase='requested'}
  $Details.steps.Add($click)
  Write-Record (Join-Path $AttemptRoot 'clone-ok-requested.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;step=$click}
  $Details.leaf_dispatch_started=$true
  [UniversalSlicerWindowsNative]::ClickObservedCloneOK([IntPtr]([long]$handle),[IntPtr]([long]$button.native_handle),[int]$Binding.pid)
  $click.phase='dispatched'
  Write-Record (Join-Path $AttemptRoot 'clone-ok-dispatched.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;step=$click}
 }
 $Details.leaf_dispatched=$true
 $deadline=[DateTime]::UtcNow.AddSeconds(5)
 while($handle -in @([UniversalSlicerWindowsNative]::OwnedWindows([int]$Binding.pid) | ForEach-Object {$_.ToInt64()})){
  if([DateTime]::UtcNow -ge $deadline){Refuse 'CLONE_DIALOG_REMAINS_AFTER_OK'}
  $null=Assert-Owned $Binding $Context;Check-Idle;Start-Sleep -Milliseconds 100
 }
}
function Filename-Field($Binding,$Tree,[long]$Handle) {
 $fields=New-Object 'System.Collections.Generic.List[object]'
 foreach($node in @($Tree.nodes | Where-Object {$_.window_handle -eq $Handle -and $_.control_type -eq 'ControlType.Edit' -and
  $_.enabled -and -not $_.offscreen -and $_.patterns -contains 'ValuePatternIdentifiers.Pattern'})){
  $element=Observed-Element $Binding $node
  $named=((Caption $node.name) -ceq 'file name')
  $label=$element.Current.LabeledBy
  if($null -ne $label -and $label.Current.ProcessId -eq $Binding.pid -and (Caption $label.Current.Name) -ceq 'file name'){$named=$true}
  if($node.parent -ge 0){
   $parent=$Tree.nodes[[int]$node.parent]
   if($parent.control_type -eq 'ControlType.ComboBox' -and (Caption $parent.name) -ceq 'file name'){$named=$true}
  }
  if($named){$fields.Add($node)}
 }
 if($fields.Count -eq 0){
  # Observed Bambu IFileDialog exposes its standard native controls only as Panes.
  # Match the labelled File name host and its actual Edit child; no control IDs.
  foreach($node in @($Tree.nodes | Where-Object {$_.window_handle -eq $Handle -and $_.class_name -ceq 'Edit' -and
   $_.native_handle -gt 0 -and $_.enabled -and -not $_.offscreen -and $_.parent -ge 0})){
   $parent=$Tree.nodes[[int]$node.parent]
   if($parent.window_handle -eq $Handle -and $parent.class_name -ceq 'AppControlHost' -and
      $parent.native_handle -gt 0 -and (Caption $parent.name) -ceq 'file name'){$fields.Add($node)}
  }
 }
 if($fields.Count -ne 1){Refuse 'SAVE_FILENAME_FIELD_NOT_UNIQUE'}
 return $fields[0]
}
function Save-Dialog($Binding,$Context,$Dialog,$Details,[string]$OutputPath=$Request.output_path) {
 $tree=$Dialog.tree;$handle=[long]$Dialog.window.handle
 $script:SaveSequence++;$saveId=$script:SaveSequence
 $Details.dialog=[ordered]@{handle=$handle;title=$Dialog.window.name}
 $field=Filename-Field $Binding $tree $handle
 if($field.patterns -contains 'ValuePatternIdentifiers.Pattern'){
  Set-ObservedValue $Binding $Context $field $OutputPath $Details
 } else {
  $null=Assert-Owned $Binding $Context;Check-Idle
  $null=Observed-Element $Binding $field
  $parent=$tree.nodes[[int]$field.parent];$null=Observed-Element $Binding $parent
  $step=[ordered]@{name='File name';method='WM_SETTEXT_then_WM_GETTEXT';phase='requested';
   window_handle=$handle;host_handle=$parent.native_handle;edit_handle=$field.native_handle;value=$OutputPath}
  $Details.steps.Add($step)
  Write-Record (Join-Path $AttemptRoot ('save-'+$saveId+'-filename-requested.json')) @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;step=$step}
  $actual=[UniversalSlicerWindowsNative]::SetObservedFileName([IntPtr]$handle,[IntPtr]([long]$parent.native_handle),
   [IntPtr]([long]$field.native_handle),[int]$Binding.pid,$OutputPath)
  $step.phase='completed';$Details.value_readback=[ordered]@{method=$step.method;value=$actual;native_handle=$field.native_handle}
  Write-Record (Join-Path $AttemptRoot ('save-'+$saveId+'-filename-completed.json')) @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;step=$step}
 }
 $null=Assert-Owned $Binding $Context;Check-Idle
 $null=Check-Contained $OutputPath $Request.workspace
 if([IO.Path]::GetExtension($OutputPath) -ine '.3mf' -or -not (Test-Path -LiteralPath (Split-Path -Parent $OutputPath) -PathType Container)){Refuse 'NEW_3MF_PATH_REQUIRED'}
 if(Test-Path -LiteralPath $OutputPath){Refuse 'SAVE_TARGET_ALREADY_EXISTS'}
 $buttons=@($tree.nodes | Where-Object {$_.window_handle -eq $handle -and (Caption $_.name) -ceq 'save' -and
  $_.enabled -and -not $_.offscreen -and ($_.control_type -eq 'ControlType.Button' -or ($_.class_name -ceq 'Button' -and $_.native_handle -gt 0))})
 if($buttons.Count -ne 1){Refuse 'SAVE_BUTTON_NOT_UNIQUE'}
 $button=$buttons[0]
 $Details.leaf_dispatch_started=$true
 if($button.patterns -contains 'InvokePatternIdentifiers.Pattern'){
  Invoke-Observed $Binding $Context $button $false $Details
 } else {
  $null=Observed-Element $Binding $button
  $step=[ordered]@{name=$button.name;method='BM_CLICK_observed_Save';phase='requested';window_handle=$handle;native_handle=$button.native_handle}
  $Details.steps.Add($step)
  Write-Record (Join-Path $AttemptRoot ('save-'+$saveId+'-button-requested.json')) @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;step=$step}
  [UniversalSlicerWindowsNative]::ClickObservedSave([IntPtr]$handle,[IntPtr]([long]$button.native_handle),[int]$Binding.pid)
  $step.phase='dispatched'
  Write-Record (Join-Path $AttemptRoot ('save-'+$saveId+'-button-dispatched.json')) @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;step=$step}
 }
 $Details.leaf_dispatched=$true
 $Details.artifact=Saved-Artifact $OutputPath
}
function Saved-Artifact([string]$Path) {
 $deadline=[DateTime]::UtcNow.AddSeconds(12)
 do {
  if(Test-Path -LiteralPath $Path -PathType Leaf){
   $stream=$null;$hasher=$null
   try {
    # An exclusive read against writers avoids hashing an actively written ZIP.
    $stream=[IO.File]::Open($Path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    if($stream.Length -gt 0){
     $hasher=[Security.Cryptography.SHA256]::Create()
     $hash=[BitConverter]::ToString($hasher.ComputeHash($stream)).Replace('-','').ToLowerInvariant()
     return [ordered]@{path=$Path;sha256=$hash;bytes=$stream.Length;file_created=$true;geometry_verified=$false}
    }
   } catch [IO.IOException] {} finally {if($null -ne $hasher){$hasher.Dispose()};if($null -ne $stream){$stream.Dispose()}}
  }
  Check-Idle;Start-Sleep -Milliseconds 150
 } while([DateTime]::UtcNow -lt $deadline)
 Refuse 'SAVE_FILE_NOT_COMPLETE'
}
function Track-OwnedKey([uint32]$Tick,[string]$Key,[long]$Handle) {
 if($null -eq $script:OwnedInputDeadline){$script:OwnedInputDeadline=[DateTime]::UtcNow.AddSeconds(40)}
 $script:OwnedInputTick=$Tick
 $script:OwnedInputEvents.Add([ordered]@{key=$Key;last_input_tick=$Tick;foreground_handle=$Handle;
  expires_utc=$script:OwnedInputDeadline.ToString('o');scope='this_bounded_action_only'})
 Check-Idle
}
function Shortcut-Spec([string]$Action,[string]$Brand,[string]$Version='') {
 $keys=@{select_all='Ctrl+A';undo='Ctrl+Z';redo='Ctrl+Y';delete_selected='Delete';clone_selected='Ctrl+K';save_as='Ctrl+Shift+S'}
 if(-not $keys.ContainsKey($Action) -or $Brand -notin @('orca','bambu','snapmaker')){Refuse 'EDITOR_SHORTCUT_UNSUPPORTED'}
 $configKey=$Action;if($Action -eq 'save_as'){$configKey='save_project_as'}
 $source=@{orca='Shortcuts.cpp:64,75,79-86; Windows DELETE_CHORD';bambu='GLCanvas3D.cpp:4791-4944; MainFrame.cpp:3230';snapmaker='GLCanvas3D.cpp:4274-4414; MainFrame.cpp:2563'}[$Brand]
 if($Brand -ceq 'snapmaker' -and $Version -ceq '2.4.2'){$source='GLCanvas3D.cpp:4618-4758; MainFrame.cpp:2611-2615'}
 return [ordered]@{chord=$keys[$Action];config_key=$configKey;
  source_commit=(Menu-Spec $Action $Brand $Version).source_commit;source=$source}
}
function Dismiss-KnownUpdate($Binding,$Context,$Tree,$Details) {
 $known=@{'orca|2.5.2'='New version of Orca Slicer';'snapmaker|2.4.1'='New version of Snapmaker Orca'}
 $key=[string]$Request.target.brand+'|'+[string]$Request.target.version
 if(-not $known.ContainsKey($key)){return $Tree}
 $updates=@($Tree.nodes | Where-Object {$_.parent -eq -1 -and $_.name -ceq $known[$key] -and
  $_.class_name -ceq '#32770' -and $_.control_type -eq 'ControlType.Window' -and
  $_.patterns -contains 'WindowPatternIdentifiers.Pattern'})
 if($updates.Count -eq 0){return $Tree}
 if($updates.Count -ne 1 -or $Tree.windows.Count -ne 2){Refuse 'UPDATE_NOTICE_AMBIGUOUS'}
 $notice=$updates[0]
 $priorMain=@($Tree.nodes | Where-Object {$_.parent -eq -1 -and $_.window_handle -ne $notice.window_handle})
 if($priorMain.Count -ne 1){Refuse 'UPDATE_NOTICE_MAIN_NOT_UNIQUE'}
 $null=Assert-Owned $Binding $Context;Check-Idle
 $element=Observed-Element $Binding $notice
 $step=[ordered]@{name=$notice.name;window_handle=$notice.window_handle;method='WindowPattern.Close';
  purpose='dismiss_only_observed_update_notice';phase='requested'}
 $Details.steps.Add($step)
 Write-Record (Join-Path $AttemptRoot 'update-notice-close-requested.json') @{
  request_sha256=$RequestSha256;source_sha256=$SourceSha256;step=$step}
 $element.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
 $step.phase='dispatched'
 $deadline=[DateTime]::UtcNow.AddSeconds(5)
 do {
  $null=Assert-Owned $Binding $Context;Check-Idle
  $after=Snapshot-Tree $Binding;$Details.update_notice_after_tree=$after
  if($notice.window_handle -notin @($after.windows | ForEach-Object {$_.handle})){
   $main=@($after.nodes | Where-Object {$_.parent -eq -1 -and $_.window_handle -eq $priorMain[0].window_handle -and
    $_.class_name -ceq $priorMain[0].class_name -and $_.control_type -ceq $priorMain[0].control_type -and $_.enabled})
   if($after.windows.Count -ne 1){Refuse 'UNEXPECTED_WINDOW_AFTER_NOTICE'}
   if($main.Count -ne 1){Start-Sleep -Milliseconds 100;continue}
   $Details.dismissed_update_notice=[ordered]@{handle=$notice.window_handle;title=$notice.name;gone=$true;main_enabled=$true}
   return $after
  }
  Start-Sleep -Milliseconds 150
 } while([DateTime]::UtcNow -lt $deadline)
 Refuse 'UPDATE_NOTICE_NOT_CLOSED'
}
function Focus-OwnedCanvas($Binding,$Context,$Tree) {
 if($Tree.windows.Count -ne 1){Refuse 'EDITOR_REQUIRES_MAIN_WINDOW_ONLY'}
 # The GLCanvas name is the default wxGLCanvas name in the older native factories.
 # No coordinates/class-only heuristic: it must be an actually observed unique visible named canvas.
 $name=if($Request.target.brand -eq 'orca'){'OrcaSceneCanvas'}else{'GLCanvas'}
 $canvases=@($Tree.nodes | Where-Object {$_.name -ceq $name -and $_.control_type -eq 'ControlType.Pane' -and
  $_.enabled -and -not $_.offscreen -and $_.native_handle -gt 0})
 if($canvases.Count -ne 1){Refuse 'EDITOR_CANVAS_NOT_UNIQUE'}
 $canvas=$canvases[0];$main=[IntPtr]([long]$canvas.window_handle)
 $null=Assert-Owned $Binding $Context;Check-Idle
 $element=Observed-Element $Binding $canvas
 if([UniversalSlicerWindowsNative]::GetForegroundWindow() -ne $main){
  if(-not [UniversalSlicerWindowsNative]::SetForegroundWindow($main)){Refuse 'OWNED_FOREGROUND_NOT_GRANTED'}
 }
 $method='already_focused';$uiaFailure=$null
 if([UniversalSlicerWindowsNative]::ForegroundFocus().ToInt64() -ne [long]$canvas.native_handle){
  try {$element.SetFocus();$method='UIAutomation.SetFocus'}
  catch {$uiaFailure='Observed UIA provider cannot focus this canvas'}
  if([UniversalSlicerWindowsNative]::ForegroundFocus().ToInt64() -ne [long]$canvas.native_handle){
   $null=Assert-Owned $Binding $Context;Check-Idle
   $method=[UniversalSlicerWindowsNative]::FocusObservedCanvas($main,[IntPtr]([long]$canvas.native_handle),[int]$Binding.pid)
  }
 }
 if([UniversalSlicerWindowsNative]::GetForegroundWindow() -ne $main -or
    [UniversalSlicerWindowsNative]::ForegroundFocus().ToInt64() -ne [long]$canvas.native_handle){Refuse 'EDITOR_CANVAS_FOCUS_UNVERIFIED'}
 return [ordered]@{name=$canvas.name;canvas_handle=$canvas.native_handle;main_window_handle=$main.ToInt64();method=$method;uia_focus_limitation=$uiaFailure}
}
function Invoke-EditorShortcut($Binding,$Context,$Tree,$Details,[string]$Action=$Request.action) {
 $spec=Shortcut-Spec $Action $Request.target.brand $Request.target.version
 if($Request.target.brand -eq 'orca'){
  $text=Get-Content -LiteralPath (Join-Path $Binding.data_directory 'OrcaSlicer.conf') -Raw
  $config=$text.Substring(0,$text.LastIndexOf('}')+1) | ConvertFrom-Json
  if($config.PSObject.Properties.Name -contains 'shortcuts' -and $config.shortcuts.PSObject.Properties.Name -contains $spec.config_key){Refuse 'EDITOR_SHORTCUT_OVERRIDDEN'}
 }
 $focus=Focus-OwnedCanvas $Binding $Context $Tree
 $Details.shortcut=[ordered]@{registration=$spec;focus=$focus;phase='requested'}
 $null=Assert-Owned $Binding $Context;Check-Idle
 $script:EditorSequence++;$editorId=$script:EditorSequence
 Write-Record (Join-Path $AttemptRoot ('editor-'+$editorId+'-'+$Action+'-shortcut-requested.json')) @{
  request_sha256=$RequestSha256;source_sha256=$SourceSha256;action=$Action;shortcut=$Details.shortcut}
 $Details.leaf_dispatch_started=$true
 $tick=[UniversalSlicerWindowsNative]::EditorShortcut([IntPtr]$focus.main_window_handle,[int]$Binding.pid,$Action)
 Track-OwnedKey $tick $spec.chord $focus.main_window_handle
 $Details.shortcut.phase='dispatched';$Details.leaf_dispatched=$true
}
function Assert-SpeedDialFocusObservation($Node) {
 if($Node.control_type -cne 'ControlType.Edit' -or (Caption $Node.name) -cne 'search actions' -or
    $Node.enabled -ne $true -or $Node.offscreen -ne $false -or
    $Node.keyboard_focusable -ne $true -or $Node.has_keyboard_focus -ne $true -or $Node.webview_root -le 0){
  Refuse 'SPEED_DIAL_FOCUSED_SEARCH_NOT_OBSERVED'
 }
}
function Type-SpeedDialQuery($Binding,$Context,$Node,$Details) {
 Assert-SpeedDialFocusObservation $Node
 $null=Assert-Owned $Binding $Context;Check-Idle
 Trace-Observation 'search_keyboard_element_requested' @{index=$Node.index;name=$Node.name;window=$Node.window_handle}
 $element=Observed-Element $Binding $Node
 if(-not $element.Current.HasKeyboardFocus -or [UniversalSlicerWindowsNative]::GetForegroundWindow().ToInt64() -ne $Node.window_handle){Refuse 'SPEED_DIAL_SEARCH_FOCUS_CHANGED'}
 $queryInput=[ordered]@{method='fixed_normal_unicode_keys';query='Open Plugins';field_name=$Node.name;
  window_handle=$Node.window_handle;focused_field_verified=$true;phase='requested'}
 $Details.speed_dial.query_input=$queryInput
 Write-Record (Join-Path $AttemptRoot 'speed-dial-search-text-requested.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;details=$queryInput}
 Trace-Observation 'search_select_all_requested' @{index=$Node.index;window=$Node.window_handle}
 $tick=[UniversalSlicerWindowsNative]::SpeedDialSelectSearch([IntPtr]([long]$Node.window_handle),[int]$Binding.pid)
 Track-OwnedKey $tick 'Ctrl+A_in_observed_Search_actions' $Node.window_handle
 $null=Assert-Owned $Binding $Context;Check-Idle
 if(-not $element.Current.HasKeyboardFocus){Refuse 'SPEED_DIAL_SEARCH_FOCUS_CHANGED'}
 Trace-Observation 'search_fixed_text_requested' @{index=$Node.index;window=$Node.window_handle}
 $tick=[UniversalSlicerWindowsNative]::SpeedDialOpenPluginsText([IntPtr]([long]$Node.window_handle),[int]$Binding.pid)
 Track-OwnedKey $tick 'fixed_Open_Plugins_search_text' $Node.window_handle
 $queryInput.phase='dispatched'
 Write-Record (Join-Path $AttemptRoot 'speed-dial-search-text-dispatched.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;details=$queryInput}
}
function Orca-SpeedDialPlugins($Binding,$Context,$InitialTree,$Details) {
 # Registered Space -> native Speed Dial -> observed Open Plugins action.
 # This never sends the webview's internal run_action message or arbitrary input.
 if($Request.target.brand -cne 'orca' -or $Request.target.version -cne '2.5.2'){Refuse 'SPEED_DIAL_VERSION_UNPROVEN'}
 $configPath=Join-Path $Binding.data_directory 'OrcaSlicer.conf'
 $configText=Get-Content -LiteralPath $configPath -Raw
 $lastBrace=$configText.LastIndexOf('}')
 if($lastBrace -lt 0){Refuse 'SPEED_DIAL_CONFIGURATION_INVALID'}
 $config=$configText.Substring(0,$lastBrace+1) | ConvertFrom-Json
 if($config.app.PSObject.Properties.Name -notcontains 'enable_speed_dial'){Refuse 'SPEED_DIAL_ENABLED_STATE_UNOBSERVED'}
 $enabled=$config.app.enable_speed_dial
 if(-not (($enabled -is [bool] -and $enabled) -or ($enabled -is [string] -and $enabled -ceq 'true'))){Refuse 'SPEED_DIAL_DISABLED'}
 if($config.PSObject.Properties.Name -contains 'shortcuts' -and $config.shortcuts.PSObject.Properties.Name -contains 'speed_dial'){Refuse 'SPEED_DIAL_SHORTCUT_OVERRIDDEN'}
 $focus=Focus-OwnedCanvas $Binding $Context $InitialTree
 $main=[IntPtr]$focus.main_window_handle
 $Details.speed_dial=[ordered]@{method='registered_Space_then_observed_UIA';source_commit='f92a7c065c5718b8ef1baac1cd704df2911238f4';
  configuration_sha256=(Digest $configPath);canvas_handle=$focus.canvas_handle;main_window_handle=$main.ToInt64();
  search_window_handle=$null;tree_observed=$null;selected_result=$null;query_input=$null}
 $null=Assert-Owned $Binding $Context;Check-Idle
 Write-Record (Join-Path $AttemptRoot 'speed-dial-space-requested.json') @{
  request_sha256=$RequestSha256;source_sha256=$SourceSha256;action='plugins_dialog';
  registered_shortcut='SpeedDial: Space';foreground_handle=$main.ToInt64();canvas_handle=$focus.canvas_handle}
 $tick=[UniversalSlicerWindowsNative]::SpeedDialSpace($main,[int]$Binding.pid)
 Write-Record (Join-Path $AttemptRoot 'speed-dial-space-dispatched.json') @{
  request_sha256=$RequestSha256;source_sha256=$SourceSha256;last_input_tick=$tick;scope='Space_only_not_Open_Plugins'}
 Track-OwnedKey $tick 'Space' $main.ToInt64()
 $oldHandles=@($InitialTree.windows | ForEach-Object {[long]$_.handle})
 $deadline=[DateTime]::UtcNow.AddSeconds(10);$field=$null;$dial=$null
 do {
  $null=Assert-Owned $Binding $Context;Check-Idle
  $tree=Snapshot-Tree $Binding;$Details.speed_dial.tree_observed=$tree
  $fields=@($tree.nodes | Where-Object {$_.window_handle -notin $oldHandles -and
   $_.control_type -eq 'ControlType.Edit' -and (Caption $_.name) -ceq 'search actions' -and
   $_.enabled -and -not $_.offscreen -and $_.patterns -contains 'ValuePatternIdentifiers.Pattern'})
  if($fields.Count -gt 1){Refuse 'SPEED_DIAL_SEARCH_AMBIGUOUS'}
  if($fields.Count -eq 1){$field=$fields[0];$dial=[long]$field.window_handle;break}
  Start-Sleep -Milliseconds 150
 } while([DateTime]::UtcNow -lt $deadline)
 if($null -eq $field){Refuse 'SPEED_DIAL_SEARCH_NOT_OBSERVED'}
 $Details.speed_dial.search_window_handle=$dial
 # The native WebView exposes this exact focused Edit through UIA. Its value
 # setter stalled in a retained run; normal fixed keyboard input preserves the
 # native HTML input event path without invoking an internal WebView message.
 Type-SpeedDialQuery $Binding $Context $field $Details
 $deadline=[DateTime]::UtcNow.AddSeconds(8);$result=$null
 do {
  $null=Assert-Owned $Binding $Context;Check-Idle
  $tree=Snapshot-Tree $Binding;$Details.speed_dial.tree_observed=$tree
  # actionLabel in the shipped JS includes the source, disambiguating plugin-defined lookalikes.
  $matches=@($tree.nodes | Where-Object {$_.window_handle -eq $dial -and
   (Caption $_.name) -ceq 'open plugins from orcaslicer' -and $_.enabled -and -not $_.offscreen})
  if($matches.Count -gt 1){Refuse 'SPEED_DIAL_RESULT_AMBIGUOUS'}
  if($matches.Count -eq 1){$result=$matches[0];break}
  Start-Sleep -Milliseconds 150
 } while([DateTime]::UtcNow -lt $deadline)
 if($null -eq $result){Refuse 'SPEED_DIAL_NATIVE_RESULT_NOT_OBSERVED'}
 $control=Observed-Element $Binding $result
 $Details.speed_dial.selected_result=[ordered]@{name=$result.name;control_type=$result.control_type;patterns=$result.patterns;selection_verified=$false}
 if($result.patterns -contains 'InvokePatternIdentifiers.Pattern'){
  $Details.leaf_dispatch_started=$true
  Invoke-Observed $Binding $Context $result $false $Details
 } elseif($result.patterns -contains 'SelectionItemPatternIdentifiers.Pattern'){
  $selection=$control.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
  if(-not $selection.Current.IsSelected){Refuse 'SPEED_DIAL_RESULT_NOT_SELECTED'}
  $Details.speed_dial.selected_result.selection_verified=$true
  $null=Assert-Owned $Binding $Context;Check-Idle
  if([UniversalSlicerWindowsNative]::GetForegroundWindow().ToInt64() -ne $dial){Refuse 'SPEED_DIAL_FOREGROUND_CHANGED'}
  $Details.leaf_dispatch_started=$true
  $tick=[UniversalSlicerWindowsNative]::SelectedActionEnter([IntPtr]$dial,[int]$Binding.pid)
  Track-OwnedKey $tick 'Enter_for_observed_selected_Open_Plugins' $dial
 } else {Refuse 'SPEED_DIAL_RESULT_ACTION_UNAVAILABLE'}
 $Details.leaf_dispatched=$true
 $dialog=Wait-Dialog $Binding $Context $oldHandles 'Plugins'
 $Details.dialog=[ordered]@{handle=$dialog.window.handle;title=$dialog.window.name;opened=$true}
}
function Invoke-TypedAction($Binding,$Context,$Record,[string]$Action=$Request.action,[string]$OutputPath='') {
 if($Action -eq 'save_as' -and $OutputPath -eq ''){
  if($Request.PSObject.Properties.Name -notcontains 'output_path'){Refuse 'SAVE_OUTPUT_PATH_REQUIRED'}
  $OutputPath=[string]$Request.output_path
 }
 $spec=Menu-Spec $Action $Request.target.brand $Request.target.version
 $details=[ordered]@{source_menu=$spec;steps=(New-Object 'System.Collections.Generic.List[object]');
  leaf_dispatch_started=$false;leaf_dispatched=$false;dialog=$null;value_readback=$null;artifact=$null;speed_dial=$null;
  shortcut=$null;dismissed_update_notice=$null}
 $Record.action_details=$details
 $tree=Snapshot-Tree $Binding;$Record.before_tree=$tree
 $tree=Dismiss-KnownUpdate $Binding $Context $tree $details
 if($Action -eq 'save_as'){
  $existing=@($tree.windows | Where-Object {(Caption $_.name) -ceq 'save file as'})
  if($existing.Count -gt 1){Refuse 'SAVE_DIALOG_AMBIGUOUS'}
  if($existing.Count -eq 1){
   $details.resumed_existing_dialog=$true
   Save-Dialog $Binding $Context @{tree=$tree;window=$existing[0]} $details $OutputPath
   $null=Assert-Owned $Binding $Context;Check-Idle
   $Record.tree=Snapshot-Tree $Binding;$Record.functional_effect_verified=$false;$Record.status='dispatched'
   return
  }
 }
 if($Action -eq 'clone_selected' -and $Request.PSObject.Properties.Name -contains 'resume_clone'){
  $title=if($Request.target.brand -eq 'bambu'){'number of copies'}else{'clone'}
  $existing=@($tree.windows | Where-Object {(Caption $_.name) -ceq $title})
  if($existing.Count -ne 1 -or $tree.windows.Count -ne 2){Refuse 'RESUME_CLONE_DIALOG_NOT_OBSERVED'}
  $details.resumed_existing_dialog=$true
  Clone-Dialog $Binding $Context @{tree=$tree;window=$existing[0]} $details
  $null=Assert-Owned $Binding $Context;Check-Idle
  $Record.tree=Snapshot-Tree $Binding;$Record.functional_effect_verified=$false;$Record.status='dispatched'
  return
 }
 $oldHandles=@($tree.windows | ForEach-Object {[long]$_.handle})
 $leaf=Find-MenuNode $tree $spec.caption
 if($null -eq $leaf -and $Action -eq 'plugins_dialog'){
  Orca-SpeedDialPlugins $Binding $Context $tree $details
  $null=Assert-Owned $Binding $Context;Check-Idle
  $Record.tree=Snapshot-Tree $Binding
  $Record.functional_effect_verified=$false;$Record.status='dispatched'
  return
 }
 if($null -eq $leaf -and $null -ne $spec.parent_caption){
  $parent=Find-MenuNode $tree $spec.parent_caption $true
  if($null -ne $parent){
   Invoke-Observed $Binding $Context $parent $true $details
   Start-Sleep -Milliseconds 150
   $tree=Snapshot-Tree $Binding
   $leaf=Find-MenuNode $tree $spec.caption
  }
 }
 if($null -eq $leaf){Invoke-EditorShortcut $Binding $Context $tree $details $Action}
 else {
  $details.leaf_dispatch_started=$true
  Invoke-Observed $Binding $Context $leaf $false $details
  $details.leaf_dispatched=$true
 }
 if($Action -eq 'clone_selected'){
  $title='Clone';if($Request.target.brand -eq 'bambu'){$title='Number of copies:'}
  $dialog=Wait-Dialog $Binding $Context $oldHandles $title
  Clone-Dialog $Binding $Context $dialog $details
 } elseif($Action -eq 'save_as'){
  $dialog=Wait-Dialog $Binding $Context $oldHandles 'Save file as'
  Save-Dialog $Binding $Context $dialog $details $OutputPath
 } elseif($Action -eq 'plugins_dialog'){
  $dialog=Wait-Dialog $Binding $Context $oldHandles 'Plugins'
  $details.dialog=[ordered]@{handle=$dialog.window.handle;title=$dialog.window.name;opened=$true}
 }
 $null=Assert-Owned $Binding $Context;Check-Idle
 $Record.tree=Snapshot-Tree $Binding
 $Record.functional_effect_verified=$false
 $Record.status='dispatched'
}
function Invoke-CopyComposition($Binding,$Context,$Record) {
 # Fixed composition of existing source-registered actions, never an arbitrary command list.
 # Check-Idle retains the original 120s initial gate and the same 40s own-input deadline.
 $sequences=@{clone_all_save_copy=@('select_all','clone_selected','save_as');undo_save_copy=@('undo','save_as');redo_save_copy=@('redo','save_as')}
 if(-not $sequences.ContainsKey([string]$Request.action)){Refuse 'COPY_COMPOSITION_UNSUPPORTED'}
 $details=[ordered]@{composition=$sequences[[string]$Request.action];steps=(New-Object 'System.Collections.Generic.List[object]');artifact=$null;baseline_artifact=$null}
 if($Request.action -eq 'clone_all_save_copy'){$details.clone_count=$Request.count}
 $Record.action_details=$details
 if($Request.PSObject.Properties.Name -contains 'resume_clone'){
  $details.composition=@('clone_selected','save_as')
  $details.baseline_artifact=$Request.resume_clone.baseline_artifact
  $details.resumed_from=$Request.resume_clone
 } else {
 $baselinePath=Join-Path $AttemptRoot 'before-action.3mf'
 if(Test-Path -LiteralPath $baselinePath){Refuse 'BASELINE_ALREADY_EXISTS'}
 $baseline=[ordered]@{action='save_baseline_copy';status='failed';before_tree=$null;tree=$null;action_details=$null;functional_effect_verified=$false}
 $details.steps.Add($baseline)
 # Pass an internal destination explicitly; never mutate the hash-bound Request.output_path.
 Invoke-TypedAction $Binding $Context $baseline 'save_as' $baselinePath
 if($baseline.status -cne 'dispatched' -or $null -eq $baseline.action_details.artifact){Refuse 'BASELINE_SAVE_NOT_DISPATCHED'}
 $details.baseline_artifact=$baseline.action_details.artifact
 $Record.before_tree=$baseline.before_tree
 Write-Record (Join-Path $AttemptRoot 'composition-baseline.json') $baseline
 }
 foreach($action in $details.composition){
  $null=Assert-Owned $Binding $Context;Check-Idle
  $step=[ordered]@{action=$action;status='failed';before_tree=$null;tree=$null;action_details=$null;functional_effect_verified=$false}
  $details.steps.Add($step)
  Invoke-TypedAction $Binding $Context $step $action
  Write-Record (Join-Path $AttemptRoot ('composition-'+$details.steps.Count+'-'+$action+'.json')) $step
  if($step.status -cne 'dispatched'){Refuse 'COMPOSITION_STEP_NOT_DISPATCHED'}
  if($null -eq $Record.before_tree){$Record.before_tree=$step.before_tree}
  $Record.tree=$step.tree
 }
 $details.artifact=$details.steps[$details.steps.Count-1].action_details.artifact
 $Record.functional_effect_verified=$false;$Record.status='dispatched'
}
function Snap-SetupControl($Tree,[long]$Handle,[string]$Step,[string]$Version='') {
 $nodes=@($Tree.nodes | Where-Object {$_.window_handle -eq $Handle -and $_.enabled -and -not $_.offscreen})
 $captions=@{get_started='get started';region_next='next';skip_telemetry='skip';printer_next='next';filament_finish='finish'}
 if(-not $captions.ContainsKey($Step)){Refuse 'SNAP_SETUP_STEP_UNSUPPORTED'}
 if($Step -eq 'region_next'){
  # The live WebView exposes region names below the bounded depth, but exposes
  # the page heading, RegionList and selected RegionItem. Preserve that choice.
  $heading=@($nodes | Where-Object {(Caption $_.name) -ceq 'please select your login region'})
  $lists=@($nodes | Where-Object {$_.automation_id -ceq 'RegionList'})
  if($heading.Count -ne 1 -or $lists.Count -ne 1){Refuse 'SNAP_REGION_PAGE_NOT_OBSERVED'}
  $regions=@($nodes | Where-Object {$_.parent -eq $lists[0].index -and $_.class_name -match '(^| )RegionItem( |$)'})
  $selected=@($regions | Where-Object {$_.class_name -match '(^| )RegionSelected( |$)'})
  if($regions.Count -lt 3 -or $selected.Count -ne 1){Refuse 'SNAP_REGION_SELECTION_NOT_OBSERVED'}
 }
 if($Step -eq 'printer_next'){
  if(@($nodes | Where-Object {(Caption $_.name) -ceq 'printer selection'}).Count -ne 1){Refuse 'SNAP_PRINTER_PAGE_NOT_OBSERVED'}
  $names=@($nodes | Where-Object {$_.name -ceq 'Snapmaker U1'})
  if($names.Count -ne 1 -or $names[0].parent -lt 0){Refuse 'SNAP_U1_LABEL_NOT_UNIQUE'}
  $group=$Tree.nodes[[int]$names[0].parent]
  if($group.class_name -cne 'PName'){Refuse 'SNAP_U1_LABEL_PARENT_CHANGED'}
  $preceding=@($nodes | Where-Object {$_.parent -eq $group.parent -and $_.index -lt $group.index} | Sort-Object index -Descending)
  if($preceding.Count -eq 0 -or $preceding[0].control_type -cne 'ControlType.CheckBox' -or
     $preceding[0].toggle_state -cne 'On'){Refuse 'SNAP_U1_SELECTION_NOT_OBSERVED'}
 }
 if($Step -eq 'filament_finish'){
  if(@($nodes | Where-Object {(Caption $_.name) -ceq 'filament selection'}).Count -ne 1){Refuse 'SNAP_FILAMENT_PAGE_NOT_OBSERVED'}
  $lists=@($nodes | Where-Object {$_.automation_id -ceq 'ItemBlockArea'})
  if($lists.Count -ne 1){Refuse 'SNAP_FILAMENT_LIST_NOT_UNIQUE'}
  $filaments=@($nodes | Where-Object {$_.control_type -ceq 'ControlType.CheckBox' -and $_.parent -eq $lists[0].index})
  $basic=@($filaments | Where-Object {$_.name -ceq 'Snapmaker PLA Basic' -and $_.patterns -contains 'TogglePatternIdentifiers.Pattern'})
  if($basic.Count -ne 1 -or $basic[0].toggle_state -notin @('On','Off')){Refuse 'SNAP_PLA_BASIC_NOT_OBSERVED'}
  if(@($filaments | Where-Object {$_.name -cne 'Snapmaker PLA Basic' -and $_.toggle_state -cne 'Off'}).Count -gt 0){Refuse 'SNAP_OTHER_FILAMENT_SELECTION_PRESENT'}
 }
 if($Step -eq 'skip_telemetry'){
  if(@($nodes | Where-Object {(Caption $_.name) -ceq 'join the program'}).Count -lt 1){Refuse 'SNAP_TELEMETRY_PAGE_NOT_OBSERVED'}
 }
 $labels=@($nodes | Where-Object {(Caption $_.name) -ceq $captions[$Step]})
 if($Step -ceq 'get_started' -and $Version -ceq '2.4.2'){
  # e8f1aa06 resources/web/guide/1/index.html:22 defines the StartBtn link.
  # UIA may expose its same-label Text child as well as the invokable link.
  $links=@($labels | Where-Object {$_.automation_id -ceq 'StartBtn' -and
   $_.control_type -ceq 'ControlType.Hyperlink' -and $_.patterns -contains 'InvokePatternIdentifiers.Pattern'})
  if($links.Count -ne 1 -or $labels.Count -gt 2){Refuse 'SNAP_START_CONTROL_NOT_UNIQUE_OR_INVOKABLE'}
  $link=$links[0]
  $children=@($labels | Where-Object {$_.index -ne $link.index})
  if($children.Count -ne ($labels.Count-1)){Refuse 'SNAP_START_LABEL_RELATION_CHANGED'}
  foreach($child in $children){
   if($child.control_type -cne 'ControlType.Text' -or $child.parent -ne $link.index -or
      $child.parent_relation -cne 'UIA_child' -or $child.process_id -ne $link.process_id -or
      $child.webview_root -ne $link.webview_root -or $child.patterns -contains 'InvokePatternIdentifiers.Pattern'){
    Refuse 'SNAP_START_LABEL_RELATION_CHANGED'
   }
  }
  return $link
 }
 if($labels.Count -ne 1){Refuse 'SNAP_SETUP_LABEL_NOT_UNIQUE'}
 $label=$labels[0]
 if($label.patterns -contains 'InvokePatternIdentifiers.Pattern'){return $label}
 # Shipped HTML places the observed Next/Skip text inside the invokable div.
 # Follow only its actual parent and exact source ID, not a caller-selected node.
 $parentIds=@{region_next='AcceptBtn';skip_telemetry='SkipBtn';printer_next='AcceptBtn';filament_finish='AcceptBtn'}
 if(-not $parentIds.ContainsKey($Step) -or $label.parent -lt 0){Refuse 'SNAP_SETUP_CONTROL_NOT_UNIQUE_OR_INVOKABLE'}
 $parents=@($nodes | Where-Object {$_.index -eq $label.parent -and $_.automation_id -ceq $parentIds[$Step] -and
  $_.patterns -contains 'InvokePatternIdentifiers.Pattern'})
 if($parents.Count -ne 1){Refuse 'SNAP_SETUP_CONTROL_NOT_UNIQUE_OR_INVOKABLE'}
 return $parents[0]
}
function Invoke-SnapSetupStep($Binding,$Context,$Record) {
 $sourceCommit='bac6fd5c1e1c23ddf057cf6471ba4ed7ed621c4c'
 $source='resources/web/guide/1/index.html;11/11.js;3/3.js;21/21.js;22/22.js;WebGuideDialog.cpp:441-703'
 if($Request.target.version -ceq '2.4.2'){
  $sourceCommit='e8f1aa06d6881c87083fcb79c674479dae22b6a7'
  $source='resources/web/guide/1/index.html:22;11/11.js:53-67;3/3.js:67-86;21/21.js:310-357;22/22.js:500-571;WebGuideDialog.cpp:441-504,633-715'
 }
 $details=[ordered]@{setup_step=$Request.setup_step;source_commit=$sourceCommit;source=$source;
  steps=(New-Object 'System.Collections.Generic.List[object]');leaf_dispatch_started=$false;leaf_dispatched=$false;
  privacy_consent_granted_by_adapter=$false;configuration_written_by_adapter=$false}
 $Record.action_details=$details
 $tree=Snapshot-Tree $Binding;$Record.before_tree=$tree
 $wizard=@($tree.windows | Where-Object {(Caption $_.name) -ceq 'setup wizard'})
 if($wizard.Count -ne 1){Refuse 'SNAP_SETUP_WIZARD_NOT_UNIQUE'}
 $control=Snap-SetupControl $tree ([long]$wizard[0].handle) ([string]$Request.setup_step) ([string]$Request.target.version)
 if($Request.setup_step -ceq 'printer_next'){$details.preserved_selection=@{model='Snapmaker U1';variant_scope='native model card enables all advertised variants';nozzle_variants=@('0.2','0.4','0.6','0.8')}}
 $details.observed_control=[ordered]@{name=$control.name;control_type=$control.control_type;window_handle=$control.window_handle;patterns=$control.patterns}
 if($Request.setup_step -ceq 'filament_finish'){
  $basic=@($tree.nodes | Where-Object {$_.window_handle -eq $wizard[0].handle -and $_.name -ceq 'Snapmaker PLA Basic' -and $_.control_type -ceq 'ControlType.CheckBox'})
  if($basic.Count -ne 1){Refuse 'SNAP_PLA_BASIC_NOT_UNIQUE'}
  $null=Assert-Owned $Binding $Context;Check-Idle
  $element=Observed-Element $Binding $basic[0]
  $toggle=$element.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
  $before=[string]$toggle.Current.ToggleState
  $step=[ordered]@{name='Snapmaker PLA Basic';method='TogglePattern.Toggle_if_Off';before=$before;after=$null;phase='observed'}
  $details.steps.Add($step)
  if($before -eq 'Off'){
   Write-Record (Join-Path $AttemptRoot 'snap-pla-basic-toggle-requested.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;step=$step}
   $toggle.Toggle();$step.phase='dispatched'
  } elseif($before -ne 'On'){Refuse 'SNAP_PLA_BASIC_TOGGLE_INDETERMINATE'}
  $toggleDeadline=[DateTime]::UtcNow.AddSeconds(2)
  do {
   $step.after=[string]$toggle.Current.ToggleState
   if($step.after -ceq 'On'){break}
   Start-Sleep -Milliseconds 100
  } while([DateTime]::UtcNow -lt $toggleDeadline)
  if($step.after -cne 'On'){Refuse 'SNAP_PLA_BASIC_READBACK_FAILED'}
  Write-Record (Join-Path $AttemptRoot 'snap-pla-basic-toggle-readback.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;step=$step}
 }
 $details.leaf_dispatch_started=$true
 Invoke-Observed $Binding $Context $control $false $details
 $details.leaf_dispatched=$true
 $null=Assert-Owned $Binding $Context;Check-Idle
 $Record.tree=Snapshot-Tree $Binding
 $Record.functional_effect_verified=$false;$Record.status='dispatched'
}
function Fixture-SaveControls($Tree) {
 $dialogs=@($Tree.windows | Where-Object {$_.name -ceq 'Orca Slicer - Save'})
 $main=@($Tree.windows | Where-Object {$_.name -ceq '*Untitled - OrcaSlicer'})
 if($dialogs.Count -ne 1 -or $main.Count -ne 1){Refuse 'EXACT_UNTITLED_FIXTURE_SAVE_DIALOG_REQUIRED'}
 $handle=$dialogs[0].handle
 $nodes=@($Tree.nodes | Where-Object {$_.window_handle -eq $handle -and $_.enabled -and -not $_.offscreen})
 $message=@($nodes | Where-Object {$_.name -ceq 'The current project has unsaved changes. Would you like to save before continuing?'})
 $labels=@($nodes | Where-Object {$_.name -ceq 'Remember my choice.' -and $_.class_name -ceq 'Static'})
 $checks=@($nodes | Where-Object {$_.class_name -ceq 'Button' -and $_.name -ceq '' -and $_.native_handle -gt 0})
 $no=@($nodes | Where-Object {$_.name -ceq 'No' -and $_.class_name -ceq 'wxWindowNR' -and $_.native_handle -gt 0})
 if($message.Count -ne 1 -or $labels.Count -ne 1 -or $checks.Count -ne 1 -or $no.Count -ne 1){Refuse 'FIXTURE_SAVE_CONTROLS_NOT_UNIQUE'}
 foreach($caption in @('Yes','Cancel')){if(@($nodes | Where-Object {$_.name -ceq $caption -and $_.class_name -ceq 'wxWindowNR'}).Count -ne 1){Refuse 'FIXTURE_SAVE_CHOICES_NOT_OBSERVED'}}
 return @{window=$dialogs[0];no=$no[0];checkbox=$checks[0];label=$labels[0]}
}
function Task-SavePreference($Binding) {
 $path=Join-Path $Binding.data_directory 'OrcaSlicer.conf'
 $text=Get-Content -LiteralPath $path -Raw
 $configuration=$text.Substring(0,$text.LastIndexOf('}')+1) | ConvertFrom-Json
 $property=$configuration.app.PSObject.Properties['save_project_choise']
 return @{path=$path;configuration_sha256=(Digest $path);present=($null -ne $property);value=$(if($null -eq $property){$null}else{$property.Value});scope='task_owned_isolated_datadir'}
}
function Close-DisposableFixture($Binding,$Context,$Record) {
 # Explicit continuation for an unchanged original task STL. No project save,
 # preference toggle, internal command id or force termination is available.
 $details=[ordered]@{fixture=$Request.fixture;source_commit='f92a7c065c5718b8ef1baac1cd704df2911238f4';
  observed_speed_dial=$null;native_close_main_window_handle=$null;preference=$null;focus=$null;no_dispatched=$false;task_preference_before=(Task-SavePreference $Binding);task_preference_after=$null;task_preference_changed=$null}
 $Record.action_details=$details
 $tree=Snapshot-Tree $Binding;$Record.before_tree=$tree
 $save=@($tree.windows | Where-Object {$_.name -ceq 'Orca Slicer - Save'})
 if($save.Count -eq 0){
  $dial=@($tree.windows | Where-Object {$_.name -ceq ''})
  if($dial.Count -eq 1 -and $tree.windows.Count -eq 2){
   $h=[long]$dial[0].handle
   $root=@($tree.nodes | Where-Object {$_.window_handle -eq $h -and $_.parent -eq -1 -and $_.class_name -ceq '#32770'})
   $web=@($tree.nodes | Where-Object {$_.window_handle -eq $h -and $_.name -ceq 'wxWebView' -and $_.webview_root -gt 0})
   if($root.Count -ne 1 -or $web.Count -ne 1){Refuse 'OWNED_SPEED_DIAL_NOT_OBSERVED'}
   # The frameless dial cannot reliably become the foreground window. The
   # normal application close path already handles this owned popup natively.
   $details.observed_speed_dial=@{handle=$h;scope='owned_popup_closed_with_application';separate_input_sent=$false}
  } elseif($tree.windows.Count -ne 1){Refuse 'FIXTURE_CLOSE_HAS_UNEXPECTED_DIALOG'}
  $main=@($tree.windows | Where-Object {$_.name -ceq '*Untitled - OrcaSlicer'})
  if($main.Count -ne 1){Refuse 'EXACT_UNTITLED_FIXTURE_WINDOW_REQUIRED'}
  $owned=Assert-Owned $Binding $Context;Check-Idle
  $owned.Refresh();$details.native_close_main_window_handle=$owned.MainWindowHandle.ToInt64()
  if($details.native_close_main_window_handle -ne $main[0].handle){Refuse 'NATIVE_CLOSE_MAIN_WINDOW_MISMATCH'}
  $Record.close_requested=$owned.CloseMainWindow()
  if(-not $Record.close_requested){Refuse 'NORMAL_CLOSE_UNAVAILABLE'}
  if($owned.WaitForExit(2000)){$Record.process_exited=$true;return}
  $tree=Snapshot-Tree $Binding
 }
 $Record.tree=$tree
 $controls=Fixture-SaveControls $tree;$handle=[long]$controls.window.handle
 $null=Observed-Element $Binding $controls.no;$null=Observed-Element $Binding $controls.checkbox
 $null=Assert-Owned $Binding $Context;Check-Idle
 $details.preference=@{name='Remember my choice.';handle=$controls.checkbox.native_handle;native_style=$controls.checkbox.native_observation.style;
  method='BM_GETCHECK_on_supported_native_style';native_state=$null;state_readable=$false;state_limitation=$null;checkbox_toggled=$false;scope='task_owned_isolated_datadir'}
 try {
  $state=[UniversalSlicerWindowsNative]::ObservedRememberCheck([IntPtr]$handle,[IntPtr]([long]$controls.checkbox.native_handle),[int]$Binding.pid)
  $details.preference.native_state=$state;$details.preference.state_readable=$true
 } catch {
  if($_.Exception.Message -notlike '*Remember preference has no readable native check state*'){throw}
  $details.preference.state_limitation='The owner-drawn checkbox does not expose a native check state; no unchecked claim or checkbox toggle.'
 }
 if(-not [UniversalSlicerWindowsNative]::SetForegroundWindow([IntPtr]$handle) -and [UniversalSlicerWindowsNative]::GetForegroundWindow().ToInt64() -ne $handle){Refuse 'FIXTURE_SAVE_FOREGROUND_NOT_GRANTED'}
 $method=[UniversalSlicerWindowsNative]::FocusObservedCanvas([IntPtr]$handle,[IntPtr]([long]$controls.no.native_handle),[int]$Binding.pid)
 $details.focus=@{name='No';native_handle=$controls.no.native_handle;method=$method;native_focus_verified=$true}
 if((Digest $Request.fixture.path) -cne $Request.fixture.sha256){Refuse 'ORIGINAL_FIXTURE_CHANGED'}
 $null=Assert-Owned $Binding $Context;Check-Idle
 Write-Record (Join-Path $AttemptRoot 'cleanup-fixture-no-requested.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;details=$details}
 $tick=[UniversalSlicerWindowsNative]::ObservedFixtureNoSpace([IntPtr]$handle,[int]$Binding.pid)
 Track-OwnedKey $tick 'Space_on_observed_focused_No' $handle
 $details.no_dispatched=$true;$Record.close_requested=$true
 Write-Record (Join-Path $AttemptRoot 'cleanup-fixture-no-dispatched.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;details=$details}
 $process=Get-Process -Id ([int]$Binding.pid) -ErrorAction SilentlyContinue
 $Record.process_exited=($null -eq $process -or $process.WaitForExit(8000))
 if(-not $Record.process_exited){Refuse 'FIXTURE_NORMAL_CLOSE_NOT_COMPLETED'}
 $details.task_preference_after=Task-SavePreference $Binding
 $details.task_preference_changed=($details.task_preference_before.present -ne $details.task_preference_after.present -or
  $details.task_preference_before.value -cne $details.task_preference_after.value)
 Write-Record (Join-Path $AttemptRoot 'cleanup-task-preference-readback.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;
  before=$details.task_preference_before;after=$details.task_preference_after;changed=$details.task_preference_changed}
}
function Start-OwnedSlicerProcess($Request,[string]$Arguments,[string]$AttemptDirectory) {
 $launchEnvironment=[ordered]@{diagnostic_only=[bool]$Request.diagnostic_webview_accessibility;variables=@{}}
 $previousWebViewArguments=[Environment]::GetEnvironmentVariable('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS','Process')
 $isolateWebView=($Request.target.brand -ceq 'snapmaker' -and $Request.target.version -ceq '2.4.2')
 $previousWebViewData=[Environment]::GetEnvironmentVariable('WEBVIEW2_USER_DATA_FOLDER','Process')
 if($isolateWebView){
  # Snap's --datadir does not change wxWebViewEdge's user-local browser profile.
  # The documented WebView2 override creates a separate browser process group.
  # Keep the existing process ancestry/SID/start-time checks for actual readback.
  $webViewData=Check-Contained (Join-Path $AttemptDirectory 'webview2') $AttemptDirectory
  if(Test-Path -LiteralPath $webViewData){Refuse 'WEBVIEW_DATA_DIRECTORY_ALREADY_EXISTS'}
  $null=New-Item -ItemType Directory -Path $webViewData -ErrorAction Stop
  $launchEnvironment.variables.WEBVIEW2_USER_DATA_FOLDER=$webViewData
  $launchEnvironment['webview_user_data_isolation']=[ordered]@{
   scope='new_task_owned_launch';directory=$webViewData;directory_newly_created=$true
   environment_scope='Process';native_execution_verified=$false
   source_commit='e8f1aa06d6881c87083fcb79c674479dae22b6a7'
   source_path='src/slic3r/GUI/Widgets/WebView.cpp:555-589'
   api_reference='https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/webview2-idl?view=webview2-1.0.2151.40#createcorewebview2environmentwithoptions'
   verification='Existing owned WebView process ancestry, session, SID and start-time checks remain required.'}
  Write-Record (Join-Path $AttemptDirectory 'launch-environment.json') @{request_sha256=$RequestSha256;source_sha256=$SourceSha256;
   target_id=$Request.target.id;target_version=$Request.target.version;status='prepared';launch_environment=$launchEnvironment}
 }
 try {
  if($isolateWebView){
   [Environment]::SetEnvironmentVariable('WEBVIEW2_USER_DATA_FOLDER',$webViewData,'Process')
  }
  if($Request.diagnostic_webview_accessibility){
   # Official WebView2 accessibility diagnostic, scoped to this child launch.
   # Preserve Orca's shipped HideCursorWhileTyping feature flag; no global env.
   $launchEnvironment.variables.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS='--disable-features=HideCursorWhileTyping --force-renderer-accessibility'
   [Environment]::SetEnvironmentVariable('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS',$launchEnvironment.variables.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS,'Process')
  }
  $started=Start-Process -FilePath $Request.target.path -ArgumentList $Arguments -WorkingDirectory $Request.data_directory -PassThru
 } finally {
  if($Request.diagnostic_webview_accessibility){[Environment]::SetEnvironmentVariable('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS',$previousWebViewArguments,'Process')}
  if($isolateWebView){[Environment]::SetEnvironmentVariable('WEBVIEW2_USER_DATA_FOLDER',$previousWebViewData,'Process')}
 }
 return [ordered]@{process=$started;environment=$launchEnvironment}
}
function Invoke-Child($Context) {
 $record=[ordered]@{schema=$Schema;attempt_id=$Request.attempt_id;action=$Request.action;status='failed'
  request_sha256=$RequestSha256;source_sha256=$SourceSha256;host=[Environment]::MachineName
  identity=(Identity);console=$Context.console;idle_seconds=0;state_scope='task_owned_gui'
  project_loaded_verified=$false;functional_effect_verified=$false;binding=$null;binding_path=$null;tree=$null;screenshot=$null
  before_tree=$null;action_details=$null;input_observations=$null
  close_requested=$false;process_exited=$false;failure=$null}
 try {
  $who=$record.identity;$console=Console-Owner
  if($who.apartment -cne 'MTA'){Refuse 'UIA_REQUIRES_MTA_WORKER'}
  if($who.system -or $who.elevated -or $who.session -ne $console.session -or
     $who.sid -cne $console.sid -or $who.sid -cne $Context.console.sid -or
     $console.session -ne $Context.console.session){Refuse 'NOT_INTERACTIVE_LIMITED_USER'}
  Write-Record $WorkerIdentityPath @{pid=$PID;start_time_utc_ticks=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks;request_sha256=$RequestSha256;source_sha256=$SourceSha256}
  $record.idle_seconds=IdleSeconds
  if($Request.action -ne 'snapshot'){Check-Idle}
  if($Request.action -eq 'launch'){
   # GUI_Init reads app.single_instance from this isolated datadir before instance_check.
   # InstanceCheck recognizes old CLI tokens that these releases' parser no longer registers.
   $launchArguments=@('--datadir',[string]$Request.data_directory)
   if($null -ne $Request.input){$launchArguments+=[string]$Request.input.path}
   $arguments=(@($launchArguments | ForEach-Object {Quote-Argument $_}) -join ' ')
   $launch=Start-OwnedSlicerProcess $Request $arguments $AttemptRoot
   $started=$launch.process;$launchEnvironment=$launch.environment
   $started.Refresh()
   $binding=[ordered]@{schema=$Schema;attempt_id=$Request.attempt_id;target_id=$Request.target.id
    executable_path=$Request.target.path;executable_sha256=$Request.target.sha256;pid=[int]$started.Id
    start_time_utc_ticks=$started.StartTime.ToUniversalTime().Ticks;start_time_utc=$started.StartTime.ToUniversalTime().ToString('o')
    session=[int]$started.SessionId;owner_sid=$who.sid;owner_user=$who.user
    data_directory=$Request.data_directory;input=$Request.input;launch_arguments=$launchArguments;launch_request_sha256=$RequestSha256
    launch_source_sha256=$SourceSha256;launch_environment=$launchEnvironment;host=[Environment]::MachineName}
   $record.binding=$binding;$record.binding_path=Join-Path $AttemptRoot 'binding.json'
   $null=Assert-Owned $binding $Context
   Write-Record $record.binding_path $binding
   $deadline=[DateTime]::UtcNow.AddSeconds(35)
   do {
    $null=Assert-Owned $binding $Context
    $handles=@([UniversalSlicerWindowsNative]::OwnedWindows([int]$binding.pid))
    if($handles.Count -gt 0){break}
    Start-Sleep -Milliseconds 250
   } while([DateTime]::UtcNow -lt $deadline)
  } else {
   $binding=Get-Content -LiteralPath $Request.binding.path -Raw | ConvertFrom-Json
   $record.binding=$binding;$record.binding_path=$Request.binding.path
  }
  $owned=Assert-Owned $binding $Context
  if($Request.action -ne 'snapshot'){Check-Idle}
  if($Request.action -eq 'close_owned'){
   if($Request.discard_owned_fixture){Close-DisposableFixture $binding $Context $record}
   else {
    $record.close_requested=$owned.CloseMainWindow()
    if(-not $record.close_requested){Refuse 'NORMAL_CLOSE_UNAVAILABLE'}
    $record.process_exited=$owned.WaitForExit(8000)
    if(-not $record.process_exited){Refuse 'NORMAL_CLOSE_PENDING_USER_DIALOG'}
   }
  } elseif($Request.action -in @('launch','snapshot')) {
   if($Request.screenshot){
    $handles=@([UniversalSlicerWindowsNative]::OwnedWindows([int]$binding.pid))
    if($handles.Count -eq 0){Refuse 'OWNED_WINDOW_NOT_READY'}
    $record.screenshot=Capture-Owned $binding $handles[0].ToInt64()
    Write-Record (Join-Path $AttemptRoot 'screenshot-observation.json') $record.screenshot
   }
   $record.tree=Snapshot-Tree $binding
   $null=Assert-Owned $binding $Context
  } elseif($Request.action -in @('clone_all_save_copy','undo_save_copy','redo_save_copy')) {
   Invoke-CopyComposition $binding $Context $record
   if($Request.screenshot){$record.screenshot=Capture-Owned $binding $record.tree.windows[0].handle}
  } elseif($Request.action -eq 'snap_setup_step') {
   Invoke-SnapSetupStep $binding $Context $record
   if($Request.screenshot){$record.screenshot=Capture-Owned $binding $record.tree.windows[0].handle}
  } else {
   Invoke-TypedAction $binding $Context $record
   if($Request.screenshot){$record.screenshot=Capture-Owned $binding $record.tree.windows[0].handle}
  }
  if($Request.action -eq 'launch' -and $null -ne $Request.input -and (Digest $Request.input.path) -cne $Request.input.sha256){Refuse 'INPUT_CHANGED_DURING_LAUNCH'}
  if($Request.action -in @('launch','snapshot','close_owned')){$record.status='verified'}
 } catch {
  $message=[string]$_.Exception.Message
  if($message.Length -gt 400){$message=$message.Substring(0,400)}
  $record.failure=$message
 } finally {
  $record.input_observations=$script:OwnedInputEvents.ToArray()
  if('UniversalSlicerWindowsNative' -as [type]){$record.key_dispatch_observations=@([UniversalSlicerWindowsNative]::KeyDispatches.ToArray())}
  Write-Record $ReceiptPath $record
 }
 return $record
}

if($RequestSha256 -notmatch '^[a-f0-9]{64}$' -or $SourceSha256 -notmatch '^[a-f0-9]{64}$'){Refuse 'HASH_REQUIRED'}
if((Digest $PSCommandPath) -cne $SourceSha256 -or (Digest $RequestPath) -cne $RequestSha256){Refuse 'SOURCE_OR_REQUEST_CHANGED'}
$Request=Get-Content -LiteralPath $RequestPath -Raw | ConvertFrom-Json
Validate-Request $Request
if($Mode -eq 'Child'){
 if($ContextSha256 -notmatch '^[a-f0-9]{64}$' -or (Digest $ContextPath) -cne $ContextSha256){Refuse 'CONTEXT_CHANGED'}
 $context=Get-Content -LiteralPath $ContextPath -Raw | ConvertFrom-Json
 if($context.request_sha256 -cne $RequestSha256 -or $context.source_sha256 -cne $SourceSha256){Refuse 'CONTEXT_SOURCE_MISMATCH'}
 $result=Invoke-Child $context
 if($result.status -in @('verified','dispatched')){exit 0}else{exit 2}
}

$taskName='VelvetOS-UniversalSlicer-'+$Request.attempt_id
$created=$false
$controller=[ordered]@{schema=$Schema;attempt_id=$Request.attempt_id;identity=(Identity)
 source_sha256=$SourceSha256;request_sha256=$RequestSha256;task_name=$null;task_removed=$false
 child_receipt_verified=$false;transport='';failure=$null}
try {
 $console=Console-Owner
 $context=[ordered]@{schema=$Schema;attempt_id=$Request.attempt_id;console=$console;host=[Environment]::MachineName
  source_sha256=$SourceSha256;request_sha256=$RequestSha256;controller=$controller.identity}
 Write-Record $ContextPath $context
 $contextHash=Digest $ContextPath
 if($controller.identity.system){
  $controller.transport='task_scheduler_limited_interactive';$controller.task_name=$taskName
  if(Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue){Refuse 'TASK_COLLISION'}
  $powershell=Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  # UI Automation requires an MTA thread without its own windows.
  # https://learn.microsoft.com/windows/win32/winauto/uiauto-threading
  $arguments='-NoLogo -NoProfile -NonInteractive -MTA -WindowStyle Hidden -File '+(Quote-Argument $PSCommandPath)+
   ' -Mode Child -RequestPath '+(Quote-Argument $RequestPath)+' -RequestSha256 '+$RequestSha256+
   ' -SourceSha256 '+$SourceSha256+' -ContextSha256 '+$contextHash
  $action=New-ScheduledTaskAction -Execute $powershell -Argument $arguments -WorkingDirectory $AttemptRoot
  $principal=New-ScheduledTaskPrincipal -UserId $console.user -LogonType Interactive -RunLevel Limited
  # Controller bounds the worker separately; never let Scheduler kill the GUI's process tree.
  $settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
  $null=Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Settings $settings
  $created=$true
  $registered=Get-ScheduledTask -TaskName $taskName
  if($registered.Principal.LogonType -ne 'Interactive' -or $registered.Principal.RunLevel -ne 'Limited'){Refuse 'TASK_PRINCIPAL_WRONG'}
  if((Digest $PSCommandPath) -cne $SourceSha256 -or (Digest $RequestPath) -cne $RequestSha256){Refuse 'SOURCE_OR_REQUEST_CHANGED'}
  Start-ScheduledTask -TaskName $taskName
  $deadline=[DateTime]::UtcNow.AddSeconds(75)
  while(-not (Test-Path -LiteralPath $ReceiptPath) -and [DateTime]::UtcNow -lt $deadline){Start-Sleep -Milliseconds 250}
  if(-not (Test-Path -LiteralPath $ReceiptPath)){Refuse 'CHILD_RECEIPT_TIMEOUT'}
 } else {
  if($controller.identity.elevated -or $controller.identity.session -ne $console.session -or $controller.identity.sid -cne $console.sid){Refuse 'CONTROLLER_NOT_SYSTEM_OR_LIMITED_CONSOLE'}
  $controller.transport='direct_limited_interactive'
  $null=Invoke-Child $context
 }
 $receipt=Get-Content -LiteralPath $ReceiptPath -Raw | ConvertFrom-Json
 if($receipt.schema -cne $Schema -or $receipt.attempt_id -cne $Request.attempt_id -or
    $receipt.source_sha256 -cne $SourceSha256 -or $receipt.request_sha256 -cne $RequestSha256 -or
    $receipt.identity.system -ne $false -or $receipt.identity.elevated -ne $false -or
    $receipt.identity.sid -cne $console.sid -or $receipt.identity.session -ne $console.session){Refuse 'CHILD_RECEIPT_IDENTITY_MISMATCH'}
 $controller.child_receipt_verified=$true
} catch {$controller.failure=[string]$_.Exception.Message}
finally {
 if($created){
  # On a hung UIA call, stop only the hash-bound PowerShell worker, never the slicer.
  if(-not (Test-Path -LiteralPath $ReceiptPath) -and (Test-Path -LiteralPath $WorkerIdentityPath)){
   try {
    $worker=Get-Content -LiteralPath $WorkerIdentityPath -Raw | ConvertFrom-Json
    $running=Get-Process -Id ([int]$worker.pid) -ErrorAction Stop
    if($worker.source_sha256 -ceq $SourceSha256 -and $worker.request_sha256 -ceq $RequestSha256 -and
       $running.ProcessName -eq 'powershell' -and $running.StartTime.ToUniversalTime().Ticks -eq [long]$worker.start_time_utc_ticks){
     Stop-Process -Id $running.Id -Force -ErrorAction Stop
     if(-not $running.WaitForExit(3000)){throw 'Exact automation worker did not exit'}
     $controller.worker_stopped=[ordered]@{pid=$running.Id;start_time_utc_ticks=$worker.start_time_utc_ticks;verified=$true}
    }
   } catch {
    $stopError=[string]$_.Exception.Message;if($stopError.Length -gt 240){$stopError=$stopError.Substring(0,240)}
    $controller.failure=([string]$controller.failure+'; WORKER_STOP_UNVERIFIED: '+$stopError)
   }
  }
  try {Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction Stop}
  catch {$controller.failure=([string]$controller.failure+'; TASK_REMOVAL_FAILED')}
 }
 $controller.task_removed=(-not [bool](Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue))
 Write-Record (Join-Path $AttemptRoot 'controller.json') $controller
}
if($controller.child_receipt_verified -and $controller.task_removed -and $receipt.status -in @('verified','dispatched')){exit 0}
exit 2
