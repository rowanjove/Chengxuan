using System;
using System.IO;
using System.Drawing;
using System.Diagnostics;
using System.Windows.Forms;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Reflection;
[assembly: AssemblyVersion("0.1.0.0")]
[assembly: AssemblyTitle("澄选")]
[assembly: AssemblyProduct("澄选")]

class Launcher : Form {
    static readonly string root=AppDomain.CurrentDomain.BaseDirectory;
    static readonly bool portable=Directory.Exists(Path.Combine(root,"runtime"));
    static readonly string python=Path.Combine(root,portable?@"runtime\python.exe":@".venv\Scripts\python.exe");
    static readonly Encoding utf=new UTF8Encoding(false);
    const string name="澄选";
    static bool silent;
    string url;
    Process home;
    bool busy;
    bool closing;
    Label state;
    FlowLayoutPanel panel;
    Timer homeMonitor;
    readonly StringBuilder homeTail=new StringBuilder();
    readonly string secret=Guid.NewGuid().ToString("N");

    static Process Spawn(string file,string args,Action<string> receive,string key) {
        var s=new ProcessStartInfo(file,args) { WorkingDirectory=root,UseShellExecute=false,
            CreateNoWindow=true,RedirectStandardOutput=true, RedirectStandardError=true,
            StandardOutputEncoding=utf, StandardErrorEncoding=utf };
        s.EnvironmentVariables["PYTHONUTF8"]="1";
        s.EnvironmentVariables["PYTHONUNBUFFERED"]="1";
        s.EnvironmentVariables["PIP_DISABLE_PIP_VERSION_CHECK"]="1";
        if(key!=null) {
            s.EnvironmentVariables["SWING_WINDOW"]=key;
            // Only the long-lived home process gets the launcher liveness contract.
            // Setup/check/daily children must remain ordinary short-lived commands.
            s.EnvironmentVariables["SWING_PARENT_PID"]=Process.GetCurrentProcess().Id.ToString();
        }
        var p=new Process{StartInfo=s};
        DataReceivedEventHandler handler=delegate(object sender,DataReceivedEventArgs e){
            if(e.Data!=null)receive(e.Data);
        };
        p.OutputDataReceived+=handler; p.ErrorDataReceived+=handler;
        p.Start();p.BeginOutputReadLine();p.BeginErrorReadLine();
        return p;
    }
    static bool Alive(Process p) {
        try { return p!=null && !p.HasExited; }
        catch(InvalidOperationException) { return false; }
    }
    static void AddTail(StringBuilder tail,string line,int limit) {
        if(String.IsNullOrEmpty(line))return;
        lock(tail) {
            tail.AppendLine(line);
            if(tail.Length>limit)tail.Remove(0,tail.Length-limit);
        }
    }
    static string Tail(StringBuilder tail) {
        lock(tail)return tail.ToString().Trim();
    }
    static void Run(string file,string args) {
        var tail=new StringBuilder();
        using(var p=Spawn(file,args,line=>{lock(tail){tail.AppendLine(line);if(tail.Length>1800)tail.Remove(0,tail.Length-1800);}},null)){
            p.WaitForExit();
            if(p.ExitCode!=0)throw new Exception("操作未完成，请检查运行环境和输入。\n"+tail);
        }
    }
    static void Setup() {
        if(portable){
            if(!File.Exists(python) || !File.Exists(Path.Combine(root,@"runtime\python311._pth"))
                || !Directory.Exists(Path.Combine(root,@"runtime\packages\pybroker")))
                throw new Exception("免安装包不完整。请将整个压缩包解压至可写入的目录。");
            return;
        }
        string pending=Path.Combine(root,"local","install.pending");
        if(File.Exists(python) && !File.Exists(pending) && Directory.Exists(Path.Combine(root,@".venv\Lib\site-packages\pybroker")))return;
        File.WriteAllText(pending,"0.1.0",utf);
        if(!File.Exists(python)) {
            try{Run("py.exe","-3.11 -m venv .venv");}
            catch(Exception e){throw new Exception("请先安装 Python 3.11 x64 和 Windows Python Launcher。\n"+e.Message);}
        }
        Run(python,"-c \"import sys; assert sys.version_info[:2]==(3,11) and sys.maxsize>2**32\"");
        Run(python,"-m pip install "+(File.Exists(@"wheelhouse\READY")?"--no-index --find-links wheelhouse ":"")+"-r requirements.lock");
        Run(python,"-m pip check");
        Run(python,"-m swing check");
        File.Delete(pending);
    }
    void ButtonFor(string title,Action action) {
        var btn=new Button{Text=title,Width=178,Height=40,Margin=new Padding(6),FlatStyle=FlatStyle.Flat,
            ForeColor=Color.White,BackColor=Color.FromArgb(27,87,202)};
        btn.FlatAppearance.BorderSize=0;
        btn.Click+=delegate{try{action();}catch(Exception ex){MessageBox.Show(ex.Message,name);}};
        panel.Controls.Add(btn);
    }
    void Perform(string title,Action action,Action complete) {
        busy=true;panel.Enabled=false;state.Text=title;
        Task.Factory.StartNew(action).ContinueWith(t=>{
            if(IsDisposed || Disposing)return;
            busy=false;panel.Enabled=true;
            try {
                if(t.IsFaulted)throw t.Exception.GetBaseException();
                state.Text="任务完成";complete();
            }catch(Exception e){
                state.Text="操作未完成";
                if(!silent)MessageBox.Show(e.Message,name);
                if(home==null){Environment.ExitCode=1;Close();}
            }
        },TaskScheduler.FromCurrentSynchronizationContext());
    }
    void Job(string title,string args) {
        Perform(title,()=>Run(python,"-m swing "+args),delegate{});
    }
    void Open() {
        if(url!=null)Process.Start(new ProcessStartInfo(url){UseShellExecute=true});
    }
    void Ui(Action action) {
        if(closing || IsDisposed || Disposing || !IsHandleCreated)return;
        try { BeginInvoke(action); }
        catch(ObjectDisposedException) {}
        catch(InvalidOperationException) {}
    }
    void HomeLine(string line) {
        AddTail(homeTail,line,5000);
        if(!Regex.IsMatch(line,@"^http://127\.0\.0\.1:[0-9]{1,5}/$"))return;
        Ui(delegate {
            if(closing || url!=null)return;
            url=line;
            panel.Enabled=true;
            state.Text="每日关注已在浏览器打开，可最小化本窗口。";
            if(silent){
                try { File.WriteAllText(@"local\test-url.txt",url,utf); }
                catch(Exception e) { AddTail(homeTail,"写入测试地址失败: "+e.Message,5000); }
                return;
            }
            try{Open();WindowState=FormWindowState.Minimized;}
            catch{state.Text="请打开 "+url;}
        });
    }
    static void PostQuit(string endpoint,string key) {
        var request=(System.Net.HttpWebRequest)System.Net.WebRequest.Create(endpoint);
        request.Method="POST";
        request.Proxy=null;
        request.Timeout=700;
        request.ReadWriteTimeout=700;
        request.ContentType="application/json";
        request.ContentLength=2;
        request.Headers["X-Launcher"]=key;
        byte[] body=utf.GetBytes("{}");
        using(var stream=request.GetRequestStream())stream.Write(body,0,body.Length);
        using(var response=(System.Net.HttpWebResponse)request.GetResponse()){}
    }
    void AskHomeToStop() {
        if(!Alive(home) || String.IsNullOrEmpty(url))return;
        try {
            var task=Task.Factory.StartNew(delegate { PostQuit(url+"quit",secret); });
            // Never let an unresponsive local server hold the window close path.
            task.Wait(850);
        }catch(Exception){}
    }
    void HomeFailure(string message) {
        if(closing)return;
        Environment.ExitCode=1;
        string detail=Tail(homeTail);
        if(!String.IsNullOrEmpty(detail))message += "\n\n"+detail;
        state.Text="主页未能运行";
        if(!silent)MessageBox.Show(message,name);
        else {
            try { File.WriteAllText(@"local\launcher-error.log",message,utf); }
            catch(Exception) {}
        }
        Close();
    }
    void MonitorHome(object sender,EventArgs e) {
        // Let an in-flight import finish before reporting a server exit.  Its
        // worker still owns the UI and must not race the monitor into Close().
        if(Alive(home) || busy)return;
        if(homeMonitor!=null)homeMonitor.Stop();
        try { home.WaitForExit(); } catch(Exception) {}
        if(closing)return;
        int code=1;
        try { code=home.ExitCode; } catch(Exception) {}
        string message=code==0 ? "每日关注主页已退出。" : "未能打开主页，请检查本地依赖和数据库。";
        // Process any pending URL callback before reporting failure.
        Ui(delegate { HomeFailure(message); });
    }
    void Serve() {
        state.Text="正在打开每日关注…";
        panel.Enabled=false;
        url=null;
        lock(homeTail)homeTail.Clear();
        try { home=Spawn(python,"-m swing home",HomeLine,secret); }
        catch(Exception e) { HomeFailure("无法启动每日关注进程。\n"+e.Message); return; }
        homeMonitor=new Timer{Interval=250};
        homeMonitor.Tick+=MonitorHome;
        homeMonitor.Start();
    }
    Launcher() {
        Text=name;StartPosition=FormStartPosition.CenterScreen;ClientSize=new Size(416,134);
        AutoScaleMode=AutoScaleMode.Dpi;AutoScaleDimensions=new SizeF(96F,96F);
        Font=new Font("Microsoft YaHei UI",10);BackColor=Color.FromArgb(242,246,253);
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        FormBorderStyle=FormBorderStyle.FixedSingle;MaximizeBox=false;
        state=new Label{Location=new Point(22,14),Size=new Size(390,42),ForeColor=Color.FromArgb(18,52,112),TextAlign=ContentAlignment.MiddleLeft};
        panel=new FlowLayoutPanel{Location=new Point(15,60),Size=new Size(390,61)};
        Controls.Add(state);Controls.Add(panel);
        ButtonFor("打开每日关注",Open);
        ButtonFor("导入通达信日线",delegate{
            using(var f=new OpenFileDialog{Filter="日线包|*.zip",RestoreDirectory=true})
                if(f.ShowDialog()==DialogResult.OK)Job("正在导入日线…","history \""+f.FileName+"\"");
        });
        if(silent){Opacity=0;ShowInTaskbar=false;}
        Shown+=delegate{Perform(File.Exists(python)?"正在启动…":"正在安装依赖，首次启动约需几分钟…",Setup,Serve);};
        FormClosing+=delegate(object sender,FormClosingEventArgs e){
            if(busy && e.CloseReason==CloseReason.UserClosing){e.Cancel=true;return;}
            if(closing)return;
            closing=true;
            if(homeMonitor!=null)homeMonitor.Stop();
            AskHomeToStop();
        };
    }
    [STAThread]
    static int Main(string[] args) {
        silent=args.Length==1 && (args[0]=="--check" || args[0]=="--serve" || args[0]=="--daily");
        try{
            Directory.SetCurrentDirectory(root);Directory.CreateDirectory("local");
            if(silent && args[0]=="--check"){Setup();Run(python,"-m swing check");return 0;}
            if(silent && args[0]=="--daily"){Setup();Run(python,"-m swing.routine");return 0;}
            if(args.Length!=0 && !silent)throw new Exception("请直接双击程序启动。");
            Application.EnableVisualStyles();Application.Run(new Launcher());
            return Environment.ExitCode;
        }catch(Exception e){
            if(!silent)MessageBox.Show(e.Message,name);
            else File.WriteAllText(@"local\launcher-error.log",e.Message,utf);
            return 1;
        }
    }
}
