<#
.SYNOPSIS
  Quaywatch agent for Windows - pushes status, uptime, CPU, memory, disks, users and network to a Quaywatch server.


.DESCRIPTION
  Works with Windows PowerShell 5.1 and PowerShell 7+. No other software needed.
  To run it permanently as a Windows service use install-agent.ps1 (download it from the Agents page of Quaywatch).

  Try it (no server needed):   powershell -ExecutionPolicy Bypass -File .\quaywatch-agent.ps1 -Print
  Run in the foreground:       powershell -ExecutionPolicy Bypass -File .\quaywatch-agent.ps1 -Url http://10.0.0.102:8088 -Token <token>

  Settings can also come from the environment: QW_URL, QW_TOKEN, QW_INTERVAL, QW_INSECURE=1,
  QW_CA (PEM file of a private CA), QW_CLIENT_CERT (.pfx) and QW_CLIENT_PASS (for servers that demand mutual TLS).
  -Once sends one report and exits (exit code 1 when Quaywatch did not accept it).
#>
param(
  [string]$Url = $(if ($env:QW_URL) { $env:QW_URL } else { $env:DOCKMON_URL }),
  [string]$Token = $(if ($env:QW_TOKEN) { $env:QW_TOKEN } else { $env:DOCKMON_TOKEN }),
  [int]$Interval = $(if ($(if ($env:QW_INTERVAL) { $env:QW_INTERVAL } else { $env:DOCKMON_INTERVAL })) { [int]$(if ($env:QW_INTERVAL) { $env:QW_INTERVAL } else { $env:DOCKMON_INTERVAL }) } else { 30 }),
  [switch]$Insecure,
  [string]$CaFile = $(if ($env:QW_CA) { $env:QW_CA } else { $env:DOCKMON_CA }),
  [string]$ClientCert = $(if ($env:QW_CLIENT_CERT) { $env:QW_CLIENT_CERT } else { $env:DOCKMON_CLIENT_CERT }),
  [string]$ClientCertPassword = $(if ($env:QW_CLIENT_PASS) { $env:QW_CLIENT_PASS } else { $env:DOCKMON_CLIENT_PASS }),
  [switch]$Print,
  [switch]$Once
)

$ErrorActionPreference = 'Stop'
$AgentVersion = '1.2'
if ($(if ($env:QW_INSECURE) { $env:QW_INSECURE } else { $env:DOCKMON_INSECURE }) -in @('1', 'true', 'yes')) { $Insecure = [switch]$true }
if ($Interval -lt 5) { $Interval = 5 }

# ------------------------------------------------------------ metrics ----
function Get-NetTotals {
  # cumulative bytes of all physical adapters that are up
  try {
    $st = Get-NetAdapter -Physical -ErrorAction Stop | Where-Object { $_.Status -eq 'Up' } | Get-NetAdapterStatistics -ErrorAction Stop
    $rx = ($st | Measure-Object -Property ReceivedBytes -Sum).Sum
    $tx = ($st | Measure-Object -Property SentBytes -Sum).Sum
    return @{ rx = [double]$rx; tx = [double]$tx }
  } catch { return $null }
}

function Get-Users {
  $names = @()
  try {
    $q = & quser.exe 2>$null
    if ($LASTEXITCODE -eq 0 -and $q) {
      foreach ($line in ($q | Select-Object -Skip 1)) {
        $first = ($line.Trim() -split '\s+')[0].TrimStart('>')
        if ($first) { $names += $first }
      }
    }
  } catch { }
  if ($names.Count -eq 0) {
    try {
      $u = (Get-CimInstance Win32_ComputerSystem).UserName
      if ($u) { $names += $u }
    } catch { }
  }
  return ,@($names)
}

$script:prevNet = Get-NetTotals
$script:prevTime = Get-Date

function Get-Report {
  $os = Get-CimInstance Win32_OperatingSystem
  $procs = @(Get-CimInstance Win32_Processor)
  $cpu = ($procs | Measure-Object -Property LoadPercentage -Average).Average
  $cores = ($procs | Measure-Object -Property NumberOfLogicalProcessors -Sum).Sum
  $memTotal = [double]$os.TotalVisibleMemorySize * 1024
  $memFree = [double]$os.FreePhysicalMemory * 1024
  $memUsed = $memTotal - $memFree
  $disks = @()
  foreach ($d in (Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3')) {
    if ($d.Size -gt 0) { $disks += @{ mount = $d.DeviceID; used = [double]($d.Size - $d.FreeSpace); total = [double]$d.Size } }
  }
  $now = Get-Date
  $net = @{ rx_kbs = $null; tx_kbs = $null }
  $cur = Get-NetTotals
  if ($cur -and $script:prevNet) {
    $dt = ($now - $script:prevTime).TotalSeconds
    if ($dt -gt 0 -and $cur.rx -ge $script:prevNet.rx -and $cur.tx -ge $script:prevNet.tx) {
      $net = @{ rx_kbs = ($cur.rx - $script:prevNet.rx) / $dt / 1024; tx_kbs = ($cur.tx - $script:prevNet.tx) / $dt / 1024 }
    }
  }
  $script:prevNet = $cur
  $script:prevTime = $now
  return @{
    agent_version = $AgentVersion
    hostname = $env:COMPUTERNAME
    os = ('{0} ({1})' -f $os.Caption.Trim(), $os.Version)
    interval = $Interval
    uptime_s = [double]($now - $os.LastBootUpTime).TotalSeconds
    cpu = $cpu
    cores = $cores
    mem = if ($memTotal -gt 0) { $memUsed / $memTotal * 100 } else { $null }
    mem_used = $memUsed
    mem_total = $memTotal
    users = Get-Users
    net = $net
    disks = $disks
  }
}

# ------------------------------------------------------------- sender ----
Add-Type -TypeDefinition @'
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

function Send-Report($report) {
  $body = ConvertTo-Json -InputObject $report -Depth 6 -Compress
  $msg = ''
  $code = [QuaywatchHttp]::Post(($Url.TrimEnd('/') + '/api/agent/report'), $Token, $body, 15000, [ref]$msg)
  if ($code -lt 200 -or $code -ge 300) {
    if ($code -eq 401) { throw 'server rejected the report: HTTP 401 (check the token)' }
    if ($code -eq 0) { throw ('no connection: ' + $msg) }
    throw ('server rejected the report: HTTP ' + $code)
  }
}

if ($Print) {
  Start-Sleep -Seconds 1
  Get-Report | ConvertTo-Json -Depth 6
  return
}
if (-not $Url -or -not $Token) { Write-Error 'Url and Token are required (-Url / -Token or QW_URL / QW_TOKEN).'; exit 2 }
[QuaywatchHttp]::Configure([bool]$Insecure, $CaFile, $ClientCert, $ClientCertPassword)

Write-Host "quaywatch-agent $AgentVersion -> $Url every ${Interval}s"
Start-Sleep -Seconds 2
$failed = $false
while ($true) {
  try { Send-Report (Get-Report); $failed = $false }
  catch { $failed = $true; Write-Host ("could not send report: " + $_.Exception.Message) }
  if ($Once) { break }
  Start-Sleep -Seconds $Interval
}
if ($failed) { exit 1 }
