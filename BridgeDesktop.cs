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
 // An empty Chromium view can survive while Thunder's downloader is healthy.
 // A missing menu image alone is not evidence of a blank window.
 public static bool WhiteView(Bitmap image){
  if(image.Width<800||image.Height<500)return false;
  for(int y=0;y<image.Height;y+=4)for(int x=0;x<image.Width;x+=4){
   Color c=image.GetPixel(x,y);
   if(c.R<250||c.G<250||c.B<250)return false;
  }
  return true;
 }
 public static bool BlankThunder(IntPtr w,string exe){
  if(w==IntPtr.Zero||GetForegroundWindow()!=w||Window(exe,false)!=w||Window(exe,true)!=IntPtr.Zero)return false;
  var title=new System.Text.StringBuilder(256);
  GetWindowText(w,title,256);
  Rectangle bounds;
  if(title.ToString()!="\u8fc5\u96f7"||!GetWindowRect(w,out bounds))return false;
  int width=bounds.Width-bounds.X-32,height=bounds.Height-bounds.Y-32;
  if(width<800||height<500||width>8192||height>8192)return false;
  using(var b=new Bitmap(width,height)){
   using(var g=Graphics.FromImage(b))g.CopyFromScreen(bounds.X+16,bounds.Y+16,0,0,b.Size);
   Rectangle after;
   return WhiteView(b)&&GetWindowRect(w,out after)&&bounds.Equals(after)&&GetForegroundWindow()==w;
  }
 }
 // Cache pixels once. Calling GetPixel twice per candidate can stall
 // the startup task for tens of seconds on a virtual display.
 static byte[] Mask(Bitmap b){
  var mask=new byte[b.Width*b.Height];
  for(int y=0;y<b.Height;y++) for(int x=0;x<b.Width;x++){
   var c=b.GetPixel(x,y);
   mask[y*b.Width+x]=(byte)(255-Math.Min(c.R,c.G));
  }
  return mask;
 }
 public static bool Click(IntPtr w,string file,bool menu){
  Rectangle r;
  if(w==IntPtr.Zero||GetForegroundWindow()!=w||!GetWindowRect(w,out r))return false;
  int left=r.X+(menu?24:180),top=r.Y+(menu?140:85);
  using(var img=new Bitmap(menu?145:320,menu?395:280))
  using(var g=Graphics.FromImage(img))
  using(var sample=new Bitmap(file)){
   g.CopyFromScreen(left,top,0,0,img.Size);
   byte[] pixels=Mask(img),pattern=Mask(sample);
   int sw=sample.Width,sh=sample.Height,iw=img.Width;
   int[] ink=new int[pattern.Length];
   int count=0;
   for(int j=0;j<sh;j++)for(int i=0;i<sw;i++)
    if(pattern[j*sw+i]>96)ink[count++]=j*iw+i;
   if(count<30)return false;
   int bx=0,by=0,best=0;
   for(int y=0;y<=img.Height-sh;y++)for(int x=0;x<=iw-sw;x++){
    int pos=y*iw+x,hit=0;
    for(int k=0;k<count;k++)if(pixels[pos+ink[k]]>90)hit++;
    if(hit*2<count)continue;
    int total=0;
    for(int j=0;j<sh;j++)for(int i=0;i<sw;i++)
     if(pixels[pos+j*iw+i]>90)total++;
    int score=200*hit/(count+total);
    if(score>best){best=score;bx=x;by=y;}
   }
   Console.WriteLine("{0} score={1} size={2}x{3}",menu?"Menu":"Agent",best,r.Width-r.X,r.Height-r.Y);
   if(best<74||GetForegroundWindow()!=w)return false;
   Rectangle now;
   if(!GetWindowRect(w,out now)||!now.Equals(r))return false;
   if(!SetCursorPos(left+bx+sw/2,top+by+sh/2))return false;
   System.Threading.Thread.Sleep(150);
   if(GetForegroundWindow()!=w)return false;
   mouse_event(2,0,0,0,0);System.Threading.Thread.Sleep(80);mouse_event(4,0,0,0,0);
   return true;
  }
 }
}
