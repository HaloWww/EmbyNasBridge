using System;
using System.Drawing;
using System.Runtime.InteropServices;
public class BridgeDesktop {
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr w,System.Text.StringBuilder text,int size);
 delegate bool Callback(IntPtr w, IntPtr l);
 [DllImport("user32.dll")] static extern bool EnumWindows(Callback cb,IntPtr l);
 [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr w);
 public static IntPtr Window(string exe,bool agent){
  IntPtr result=IntPtr.Zero;
  EnumWindows(delegate(IntPtr w,IntPtr l){
   Rectangle rect;
   if(!IsWindowVisible(w)||!GetWindowRect(w,out rect))return true;
   int width=rect.Width-rect.X, height=rect.Height-rect.Y;
   if(width<400||height<250)return true;
   try{
    var p=System.Diagnostics.Process.GetProcessById(Pid(w));
    if(!string.Equals(p.MainModule.FileName,exe,StringComparison.OrdinalIgnoreCase))return true;
    var t=new System.Text.StringBuilder(256);
    GetWindowText(w,t,256);
    if(agent ? t.ToString()=="NAS Agent" : width>=850 && height>=550){
     result=w;return false;
    }
   }catch(System.ComponentModel.Win32Exception){}catch(ArgumentException){}
   return true;
  },IntPtr.Zero);
  return result;
 }
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr w);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr w,int cmd);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr w,out Rectangle r);
 [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr w,out int id);
 [DllImport("user32.dll")] static extern bool SetCursorPos(int x,int y);
 [DllImport("user32.dll")] static extern void mouse_event(int a,int x,int y,int b,int c);
 public static int Pid(IntPtr w){int id;GetWindowThreadProcessId(w,out id);return id;}
 public static bool Click(IntPtr w,string file,bool menu){
  Rectangle r;
  if(w==IntPtr.Zero||GetForegroundWindow()!=w||!GetWindowRect(w,out r))return false;
  int left=r.X+(menu?35:180),top=r.Y+(menu?165:110);
  using(var img=new Bitmap(menu?125:290,menu?345:265))
  using(var g=Graphics.FromImage(img))
  using(var sample=new Bitmap(file)){
   g.CopyFromScreen(left,top,0,0,img.Size);
   for(int y=0;y<img.Height-sample.Height;y++)for(int x=0;x<img.Width-sample.Width;x++){
    int bad=0;
    for(int j=0;j<sample.Height&&bad<22;j+=2)
     for(int i=0;i<sample.Width&&bad<22;i+=2)
      if((sample.GetPixel(i,j).G<157)!=(img.GetPixel(x+i,y+j).G<157))bad++;
    if(bad>=22)continue;
    if(GetForegroundWindow()!=w)return false;
    SetCursorPos(left+x+sample.Width/2,top+y+sample.Height/2);
    System.Threading.Thread.Sleep(200);
    if(GetForegroundWindow()!=w)return false;
    mouse_event(2,0,0,0,0);System.Threading.Thread.Sleep(80);mouse_event(4,0,0,0,0);
    return true;
   }
  }
  return false;
 }
}
