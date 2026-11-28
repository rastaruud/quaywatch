#Requires -Version 5.1
<#
.SYNOPSIS
  Installs the Quaywatch agent on Windows as a real Windows service.

.DESCRIPTION
  Must run in an elevated PowerShell (Run as administrator). Works with Windows PowerShell 5.1 and PowerShell 7+.
  The copy you download from the Agents page of Quaywatch already contains the address, the port and the token,
  so you only have to start it:

      powershell -ExecutionPolicy Bypass -File .\install-agent.ps1

  Otherwise give the details yourself:

      .\install-agent.ps1 -Url http://quaywatch.lan:8088 -Token <token from the Agents page>

  -Interval 30            seconds between reports
  -CaFile ca.pem          PEM file of the CA that signed Quaywatch's HTTPS certificate (private CA)
  -Insecure               accept any HTTPS certificate (not recommended)
  -ClientCert agent.pfx -ClientCertPassword secret     client certificate if Quaywatch demands mutual TLS
  -InstallDir 'D:\Quaywatch Agent'                       default: C:\Program Files\Quaywatch Agent
  -NoService              use a scheduled task (SYSTEM, at startup) instead of a Windows service
  -Force                  install even if Quaywatch rejects the test report
  -Status                 show whether the agent is running
  -Uninstall              stop and remove the service/task and the files
#>
[CmdletBinding()]
param(
  [string]$Url,
  [string]$Token,
  [int]$Interval = 30,
  [string]$CaFile,
  [switch]$Insecure,
  [string]$ClientCert,
  [string]$ClientCertPassword,
  [string]$InstallDir,
  [switch]$NoService,
  [switch]$Force,
  [switch]$Status,
  [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'

# ---- values Quaywatch fills in when you download this script from the Agents page (ignored while they still start with @@) ----
$Baked = @{ Url = '@@DM_URL@@'; Token = '@@DM_TOKEN@@'; Sha256 = '@@DM_SHA256@@'; Insecure = '@@DM_INSECURE@@'; Ca = '@@DM_CA@@' }
# -----------------------------------------------------------------------------------------------------------------------------
function Get-Baked([string]$key) {
  $v = $Baked[$key]
  if ($v -and -not $v.StartsWith('@@')) { return $v }
  return ''
}

$ServiceName = 'QuaywatchAgent'
$OldServiceName = 'DockMonAgent'   # agents installed before the rename
function Say([string]$m) { Write-Host $m }
function Fail([string]$m) { Write-Host ('ERROR: ' + $m) -ForegroundColor Red; exit 1 }

if ($PSVersionTable.PSVersion.Major -ge 6 -and -not $IsWindows) { Fail 'this installer is for Windows. On Linux or Synology use install-agent.sh.' }

# ------------------------------------------------------------ admin ----
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { Fail 'this installer has to run as Administrator. Right-click PowerShell > "Run as administrator", then start the script again.' }

if (-not $InstallDir) {
  $pf = $env:ProgramW6432
  if (-not $pf) { $pf = $env:ProgramFiles }
  $InstallDir = Join-Path $pf 'Quaywatch Agent'
}
$LegacyDir = Join-Path $env:ProgramData 'dockmon-agent'   # install location of the old DockMon agent
$PsExe = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Invoke-Native([string]$exe, [string[]]$argList) {
  # native tools may write to stderr; that must not abort the script
  $old = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { $out = & $exe @argList 2>&1 | ForEach-Object { "$_" } } finally { $ErrorActionPreference = $old }
  return [pscustomobject]@{ Code = $LASTEXITCODE; Output = ($out -join "`n") }
}

function Remove-OldDockMonAgent {
  $o = Get-Service -Name $OldServiceName -ErrorAction SilentlyContinue
  if ($o) {
    if ($o.Status -ne 'Stopped') { Stop-Service -Name $OldServiceName -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2 }
    [void](Invoke-Native 'sc.exe' @('delete', $OldServiceName))
  }
  $t = Get-ScheduledTask -TaskName $OldServiceName -ErrorAction SilentlyContinue
  if ($t) { Stop-ScheduledTask -TaskName $OldServiceName -ErrorAction SilentlyContinue; Unregister-ScheduledTask -TaskName $OldServiceName -Confirm:$false -ErrorAction SilentlyContinue }
  foreach ($d in @((Join-Path $env:ProgramFiles 'DockMon Agent'), $LegacyDir)) {
    if ((Test-Path -LiteralPath $d) -and ((Test-Path -LiteralPath (Join-Path $d 'dockmon-agent.ps1')) -or (Test-Path -LiteralPath (Join-Path $d 'config.json')))) {
      Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue
    }
  }
}

function Remove-AgentTask {
  $t = Get-ScheduledTask -TaskName $ServiceName -ErrorAction SilentlyContinue
  if ($t) {
    Stop-ScheduledTask -TaskName $ServiceName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $ServiceName -Confirm:$false -ErrorAction SilentlyContinue
  }
}

function Stop-AgentService {
  $s = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
  if ($s -and $s.Status -ne 'Stopped') {
    Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
    try { $s.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(20)) } catch { }
  }
}

# --------------------------------------------------------- uninstall ----
if ($Uninstall) {
  Say 'Removing the Quaywatch agent ...'
  Remove-OldDockMonAgent
  Stop-AgentService
  if (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) { [void](Invoke-Native 'sc.exe' @('delete', $ServiceName)) }
  Remove-AgentTask
  foreach ($d in @($InstallDir, $LegacyDir)) {
    if ((Test-Path -LiteralPath $d) -and ((Test-Path -LiteralPath (Join-Path $d 'quaywatch-agent.ps1')) -or (Test-Path -LiteralPath (Join-Path $d 'config.json')))) {
      Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue
    }
  }
  Say 'Done.'
  exit 0
}

# ------------------------------------------------------------ status ----
if ($Status) {
  $s = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
  $t = Get-ScheduledTask -TaskName $ServiceName -ErrorAction SilentlyContinue
  if ($s) { Say ('Windows service ' + $ServiceName + ': ' + $s.Status) }
  elseif ($t) { Say ('Scheduled task ' + $ServiceName + ': ' + $t.State) }
  else { Say 'not installed'; exit 1 }
  $log = Join-Path $InstallDir 'agent.log'
  if (Test-Path -LiteralPath $log) { Say '--- last log lines ---'; Get-Content -LiteralPath $log -Tail 8 }
  exit 0
}

# --------------------------------------------------------- validation ----
if (-not $Url) { $Url = $(if ($env:QW_URL) { $env:QW_URL } else { $env:QW_URL }) }
if (-not $Url) { $Url = Get-Baked 'Url' }
if (-not $Token) { $Token = $(if ($env:QW_TOKEN) { $env:QW_TOKEN } else { $env:QW_TOKEN }) }
if (-not $Token) { $Token = Get-Baked 'Token' }
if (-not $Insecure -and ((Get-Baked 'Insecure') -eq '1' -or ($env:QW_INSECURE -eq '1' -or $env:QW_INSECURE -eq '1'))) { $Insecure = [switch]$true }
if ($Url -notmatch '^https?://[A-Za-z0-9._~:/?#@!&=+,%-]+$') { Fail 'the URL is missing or not valid (use -Url http://host:8088).' }
if ($Token -notmatch '^[A-Za-z0-9_-]{20,100}$') { Fail 'the token is missing or not valid (use -Token <token from the Agents page>).' }
if ($Interval -lt 5 -or $Interval -gt 3600) { Fail '-Interval must be 5 to 3600 seconds.' }
$Url = $Url.TrimEnd('/')
if ($Url.StartsWith('http://')) { Write-Warning "$Url is plain HTTP: the token and the metrics travel unencrypted. Use HTTPS outside a trusted LAN." }
foreach ($f in @($CaFile, $ClientCert)) { if ($f -and -not (Test-Path -LiteralPath $f)) { Fail "cannot read file: $f" } }
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('quaywatch-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
if (-not $CaFile -and (Get-Baked 'Ca')) {
  $CaFile = Join-Path $tmp 'baked-ca.pem'
  try { [IO.File]::WriteAllBytes($CaFile, [Convert]::FromBase64String((Get-Baked 'Ca'))) } catch { Fail 'the CA certificate built into this download is damaged.' }
}

# ---------------------------------------------------------- download ----
$httpCs = @'
using System;
using System.IO;
using System.Net;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;
using System.Text;

public static class QuaywatchHttp
{
    public static bool Insecure;
    static X509Certificate2 _ca;
    static X509Certificate2 _client;

    public static void Configure(bool insecure, string caFile, string clientPfx, string clientPassword)
    {
        Insecure = insecure;
        if (!String.IsNullOrEmpty(caFile)) { _ca = new X509Certificate2(caFile); }
        if (!String.IsNullOrEmpty(clientPfx)) { _client = new X509Certificate2(clientPfx, clientPassword, X509KeyStorageFlags.MachineKeySet); }
        ServicePointManager.ServerCertificateValidationCallback = new RemoteCertificateValidationCallback(Validate);
        try { ServicePointManager.SecurityProtocol = (SecurityProtocolType)(3072 | 12288); }   // TLS 1.2 + 1.3
        catch (Exception) { ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072; }  // TLS 1.2 only
    }

    static bool Validate(object sender, X509Certificate cert, X509Chain chain, SslPolicyErrors errors)
    {
        if (errors == SslPolicyErrors.None) return true;
        if (Insecure) return true;
        if (_ca == null || cert == null) return false;
        if ((errors & SslPolicyErrors.RemoteCertificateNameMismatch) != 0) return false;
        if ((errors & SslPolicyErrors.RemoteCertificateNotAvailable) != 0) return false;
        try
        {
            X509Chain c = new X509Chain();
            c.ChainPolicy.RevocationMode = X509RevocationMode.NoCheck;
            c.ChainPolicy.VerificationFlags = X509VerificationFlags.AllowUnknownCertificateAuthority;
            c.ChainPolicy.ExtraStore.Add(_ca);
            c.Build(new X509Certificate2(cert));
            foreach (X509ChainStatus st in c.ChainStatus)
            {
                if (st.Status != X509ChainStatusFlags.UntrustedRoot && st.Status != X509ChainStatusFlags.PartialChain
                    && st.Status != X509ChainStatusFlags.NoError) return false;
            }
            foreach (X509ChainElement e in c.ChainElements)
            {
                if (e.Certificate.Thumbprint == _ca.Thumbprint) return true;
            }
        }
        catch (Exception) { }
        return false;
    }

    static HttpWebRequest Make(string url, string method, string token, int timeoutMs)
    {
        HttpWebRequest r = (HttpWebRequest)WebRequest.Create(url);
        r.Method = method;
        r.Timeout = timeoutMs;
        r.ReadWriteTimeout = timeoutMs;
        r.UserAgent = "quaywatch-agent-windows";
        r.AllowAutoRedirect = false;
        r.Proxy = null;
        if (!String.IsNullOrEmpty(token)) r.Headers["Authorization"] = "Bearer " + token;
        if (_client != null) r.ClientCertificates.Add(_client);
        return r;
    }

    // Returns the HTTP status code (0 = no connection); message holds the body or the error text.
    public static int Post(string url, string token, string json, int timeoutMs, out string message)
    {
        try
        {
            HttpWebRequest r = Make(url, "POST", token, timeoutMs);
            byte[] data = Encoding.UTF8.GetBytes(json);
            r.ContentType = "application/json";
            r.ContentLength = data.Length;
            using (Stream s = r.GetRequestStream()) { s.Write(data, 0, data.Length); }
            using (HttpWebResponse resp = (HttpWebResponse)r.GetResponse())
            using (StreamReader sr = new StreamReader(resp.GetResponseStream())) { message = sr.ReadToEnd(); return (int)resp.StatusCode; }
        }
        catch (WebException ex)
        {
            HttpWebResponse resp = ex.Response as HttpWebResponse;
            message = ex.Message;
            return resp != null ? (int)resp.StatusCode : 0;
        }
        catch (Exception ex) { message = ex.Message; return 0; }
    }

    public static int Download(string url, string file, int timeoutMs, out string message)
    {
        try
        {
            HttpWebRequest r = Make(url, "GET", null, timeoutMs);
            using (HttpWebResponse resp = (HttpWebResponse)r.GetResponse())
            using (Stream rs = resp.GetResponseStream())
            using (FileStream fs = new FileStream(file, FileMode.Create))
            {
                byte[] buf = new byte[16384]; int n;
                while ((n = rs.Read(buf, 0, buf.Length)) > 0) fs.Write(buf, 0, n);
                message = "ok"; return (int)resp.StatusCode;
            }
        }
        catch (WebException ex)
        {
            HttpWebResponse resp = ex.Response as HttpWebResponse;
            message = ex.Message;
            return resp != null ? (int)resp.StatusCode : 0;
        }
        catch (Exception ex) { message = ex.Message; return 0; }
    }
}
'@
if (-not ('QuaywatchHttp' -as [type])) { Add-Type -TypeDefinition $httpCs }
try {
  [QuaywatchHttp]::Configure([bool]$Insecure, $CaFile, $ClientCert, $ClientCertPassword)
} catch { Fail ('cannot load the certificate files: ' + $_.Exception.Message) }

try {
  $msg = ''
  Say "Downloading the agent from $Url ..."
  $agentTmp = Join-Path $tmp 'quaywatch-agent.ps1'
  $code = [QuaywatchHttp]::Download("$Url/agent/quaywatch-agent.ps1", $agentTmp, 60000, [ref]$msg)
  if ($code -ne 200) { Fail "cannot download $Url/agent/quaywatch-agent.ps1 ($msg). Check the address, the firewall and, for HTTPS, the certificate (-CaFile)." }
  $got = (Get-FileHash -Algorithm SHA256 -LiteralPath $agentTmp).Hash.ToLower()
  $expect = (Get-Baked 'Sha256').ToLower()
  if (-not $expect) {
    $sums = Join-Path $tmp 'SHA256SUMS'
    if ([QuaywatchHttp]::Download("$Url/agent/SHA256SUMS", $sums, 30000, [ref]$msg) -eq 200) {
      foreach ($line in (Get-Content -LiteralPath $sums)) {
        if ($line -match '^([0-9a-fA-F]{64})\s+\*?quaywatch-agent\.ps1\s*$') { $expect = $Matches[1].ToLower() }
      }
    }
  }
  if ($expect) {
    if ($got -ne $expect) { Fail "the downloaded agent does not match its checksum (expected $expect, got $got) - not installing." }
    Say "Checksum ok ($got)"
  } else { Write-Warning 'no checksum available, the agent file could not be verified.' }

  $perr = $null; $ptok = $null
  [void][System.Management.Automation.Language.Parser]::ParseFile($agentTmp, [ref]$ptok, [ref]$perr)
  if ($perr -and $perr.Count -gt 0) { Fail 'the downloaded agent is not a valid PowerShell script.' }

  # ----------------------------------------------------- connection test ----
  Say 'Testing the connection and the token ...'
  $envNames = 'QW_URL', 'QW_TOKEN', 'QW_INTERVAL', 'QW_INSECURE', 'QW_CA', 'QW_CLIENT_CERT', 'QW_CLIENT_PASS'
  $saved = @{}
  foreach ($n in $envNames) { $saved[$n] = [Environment]::GetEnvironmentVariable($n, 'Process') }
  try {
    $(if ($env:QW_URL) { $env:QW_URL } else { $env:QW_URL }) = $Url; $(if ($env:QW_TOKEN) { $env:QW_TOKEN } else { $env:QW_TOKEN }) = $Token; $env:QW_INTERVAL = [string]$Interval
    $env:QW_INSECURE = $(if ($Insecure) { '1' } else { '0' })
    $env:QW_CA = $CaFile; $env:QW_CLIENT_CERT = $ClientCert; $env:QW_CLIENT_PASS = $ClientCertPassword
    $test = Invoke-Native $PsExe @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $agentTmp, '-Once')
  } finally {
    foreach ($n in $envNames) { [Environment]::SetEnvironmentVariable($n, $saved[$n], 'Process') }
  }
  if ($test.Code -ne 0) {
    Say $test.Output
    if ($Force) { Write-Warning 'the test report failed; installing anyway because of -Force.' }
    else { Fail 'Quaywatch did not accept a test report (see above). Check the URL, the token and any firewall, or use -Force.' }
  }

  # --------------------------------------------------------- install ----
  Say "Installing into $InstallDir ..."
  Stop-AgentService
  Remove-OldDockMonAgent
  Remove-AgentTask
  New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
  # only SYSTEM and Administrators may read the folder (it holds the token); SIDs work on every language of Windows
  $r = Invoke-Native 'icacls.exe' @($InstallDir, '/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F')
  if ($r.Code -ne 0) { Fail ('could not restrict the permissions of the install folder: ' + $r.Output) }

  Copy-Item -LiteralPath $agentTmp -Destination (Join-Path $InstallDir 'quaywatch-agent.ps1') -Force
  $caPath = ''; $pfxPath = ''
  if ($CaFile) { $caPath = Join-Path $InstallDir 'ca.pem'; Copy-Item -LiteralPath $CaFile -Destination $caPath -Force }
  if ($ClientCert) { $pfxPath = Join-Path $InstallDir 'client.pfx'; Copy-Item -LiteralPath $ClientCert -Destination $pfxPath -Force }
  $lines = @("QW_URL=$Url", "QW_TOKEN=$Token", "QW_INTERVAL=$Interval", ('QW_INSECURE=' + $(if ($Insecure) { '1' } else { '0' })))
  if ($caPath) { $lines += "QW_CA=$caPath" }
  if ($pfxPath) { $lines += "QW_CLIENT_CERT=$pfxPath" }
  if ($ClientCertPassword) { $lines += "QW_CLIENT_PASS=$ClientCertPassword" }
  [IO.File]::WriteAllLines((Join-Path $InstallDir 'agent.env'), $lines, (New-Object Text.UTF8Encoding($false)))

  $runner = @'
# Starts the agent with the settings from agent.env (used by the scheduled-task variant).
foreach ($line in Get-Content -LiteralPath (Join-Path $PSScriptRoot 'agent.env')) {
  if ($line -match '^([A-Z_]+)=(.*)$') { Set-Item -Path ('Env:' + $Matches[1]) -Value $Matches[2] }
}
& (Join-Path $PSScriptRoot 'quaywatch-agent.ps1') *>> (Join-Path $PSScriptRoot 'agent.log')
'@
  Set-Content -LiteralPath (Join-Path $InstallDir 'run-agent.ps1') -Value $runner -Encoding ASCII

  $viaService = $false
  if (-not $NoService) {
    $csc = @((Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'), (Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe')) |
      Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (-not $csc) { Write-Warning 'the .NET Framework compiler was not found; using a scheduled task instead of a service.' }
    else {
      $svcCs = @'
using System;
using System.Diagnostics;
using System.IO;
using System.ServiceProcess;
using System.Threading;

public class QuaywatchAgentService : ServiceBase
{
    Process child;
    Thread worker;
    volatile bool stopping;
    string dir;
    string logFile;
    readonly object logLock = new object();

    public QuaywatchAgentService()
    {
        ServiceName = "QuaywatchAgent";
        CanStop = true;
        CanShutdown = true;
        AutoLog = true;
        dir = AppDomain.CurrentDomain.BaseDirectory;
        logFile = Path.Combine(dir, "agent.log");
    }

    void Log(string text)
    {
        try
        {
            lock (logLock)
            {
                FileInfo fi = new FileInfo(logFile);
                if (fi.Exists && fi.Length > 1000000)
                {
                    string old = logFile + ".1";
                    if (File.Exists(old)) File.Delete(old);
                    File.Move(logFile, old);
                }
                File.AppendAllText(logFile, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + text + Environment.NewLine);
            }
        }
        catch (Exception) { }
    }

    void OnLine(object sender, DataReceivedEventArgs e)
    {
        if (e.Data != null && e.Data.Length > 0) Log(e.Data);
    }

    protected override void OnStart(string[] args)
    {
        stopping = false;
        worker = new Thread(Run);
        worker.IsBackground = true;
        worker.Start();
    }

    protected override void OnStop() { Shutdown(); }
    protected override void OnShutdown() { Shutdown(); }

    void Shutdown()
    {
        stopping = true;
        try { if (child != null && !child.HasExited) child.Kill(); } catch (Exception) { }
        if (worker != null) worker.Join(10000);
    }

    void Run()
    {
        while (!stopping)
        {
            try
            {
                string ps = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
                string script = Path.Combine(dir, "quaywatch-agent.ps1");
                ProcessStartInfo psi = new ProcessStartInfo(ps, "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + script + "\"");
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.WorkingDirectory = dir;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                foreach (string line in File.ReadAllLines(Path.Combine(dir, "agent.env")))
                {
                    int eq = line.IndexOf('=');
                    if (eq > 0) psi.EnvironmentVariables[line.Substring(0, eq).Trim()] = line.Substring(eq + 1);
                }
                child = Process.Start(psi);
                child.OutputDataReceived += OnLine;
                child.ErrorDataReceived += OnLine;
                child.BeginOutputReadLine();
                child.BeginErrorReadLine();
                Log("agent process started (pid " + child.Id + ")");
                child.WaitForExit();
                Log("agent process ended with exit code " + child.ExitCode);
            }
            catch (Exception ex) { Log("could not run the agent: " + ex.Message); }
            for (int i = 0; i < 100 && !stopping; i++) Thread.Sleep(100);
        }
    }

    public static void Main()
    {
        ServiceBase.Run(new QuaywatchAgentService());
    }
}
'@
      $svcSrc = Join-Path $tmp 'service.cs'
      Set-Content -LiteralPath $svcSrc -Value $svcCs -Encoding ASCII
      $exe = Join-Path $InstallDir 'quaywatch-agent-svc.exe'
      $c = Invoke-Native $csc @('/nologo', '/optimize', '/target:exe', "/out:$exe", '/reference:System.ServiceProcess.dll', $svcSrc)
      if ($c.Code -ne 0) { Write-Warning ('could not build the service wrapper, using a scheduled task instead: ' + $c.Output) }
      else {
        $bin = '"' + $exe + '"'
        if (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) {
          $cim = Get-CimInstance -ClassName Win32_Service -Filter "Name='$ServiceName'"
          [void](Invoke-CimMethod -InputObject $cim -MethodName Change -Arguments @{ PathName = $bin })
          [void](Invoke-Native 'sc.exe' @('config', $ServiceName, 'start=', 'delayed-auto'))
        } else {
          New-Service -Name $ServiceName -BinaryPathName $bin -DisplayName 'Quaywatch Agent' -StartupType Automatic `
            -Description 'Sends status, CPU, memory, disk and network figures to Quaywatch.' | Out-Null
          [void](Invoke-Native 'sc.exe' @('config', $ServiceName, 'start=', 'delayed-auto'))
        }
        [void](Invoke-Native 'sc.exe' @('failure', $ServiceName, 'reset=', '86400', 'actions=', 'restart/30000/restart/60000/restart/60000'))
        Start-Service -Name $ServiceName
        Start-Sleep -Seconds 6
        $svc = Get-Service -Name $ServiceName
        if ($svc.Status -eq 'Running') { $viaService = $true }
        else {
          Write-Warning ('the service did not start (' + $svc.Status + '); using a scheduled task instead.')
          Stop-AgentService
          [void](Invoke-Native 'sc.exe' @('delete', $ServiceName))
        }
      }
    }
  }

  if (-not $viaService) {
    $arg = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $InstallDir 'run-agent.ps1') + '"'
    $action = New-ScheduledTaskAction -Execute $PsExe -Argument $arg
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName $ServiceName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    Start-ScheduledTask -TaskName $ServiceName
    Start-Sleep -Seconds 4
  }

  # leftovers of the old v1.1 script installer
  if (Test-Path -LiteralPath (Join-Path $LegacyDir 'config.json')) { Remove-Item -LiteralPath $LegacyDir -Recurse -Force -ErrorAction SilentlyContinue }

  Say ''
  if ($viaService) { Say "Installed and running as the Windows service '$ServiceName' (Services.msc > Quaywatch Agent)." }
  else { Say "Installed and running as the scheduled task '$ServiceName' (runs as SYSTEM at startup)." }
  Say "  log:     $(Join-Path $InstallDir 'agent.log')"
  Say "  status:  .\install-agent.ps1 -Status        remove: .\install-agent.ps1 -Uninstall"
  Say 'The device shows up as "up" in Quaywatch within about a minute.'
}
finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
