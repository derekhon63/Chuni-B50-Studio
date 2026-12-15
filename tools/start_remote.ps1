#requires -Version 5.1
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$LocalPort = 8081
$AppPort = 8080
$CaddyfilePath = Join-Path $PSScriptRoot 'Caddyfile'

$script:CaddyProc = $null
$script:WatchdogProc = $null
$script:TailscalePath = $null
$script:FunnelPort = $null
$script:FunnelApplied = $false
$script:CleanupDone = $false

function Write-Log {
	param(
		[string]$Message,
		[string]$Level = 'INFO'
	)
	$timestamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
	Write-Host ("[{0}] [{1}] {2}" -f $timestamp, $Level, $Message)
}

function Resolve-CaddyPath {
	$cmd = Get-Command -Name 'caddy' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
	if ($cmd -and (Test-Path -LiteralPath $cmd.Source -PathType Leaf)) {
		return $cmd.Source
	}

	$candidates = New-Object System.Collections.Generic.List[string]
	if ($env:LOCALAPPDATA) {
		$candidates.Add((Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\caddy.exe'))
		$pkgRoot = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'
		if (Test-Path -LiteralPath $pkgRoot) {
			Get-ChildItem -LiteralPath $pkgRoot -Directory -Filter 'CaddyServer.Caddy_*' -ErrorAction SilentlyContinue | ForEach-Object {
				Get-ChildItem -LiteralPath $_.FullName -Recurse -Filter 'caddy.exe' -File -ErrorAction SilentlyContinue | ForEach-Object {
					$candidates.Add($_.FullName)
				}
			}
		}
	}
	foreach ($root in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {
		if ($root) {
			$candidates.Add((Join-Path $root 'Caddy\caddy.exe'))
		}
	}

	foreach ($candidate in $candidates) {
		if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
			return $candidate
		}
	}
	throw "找不到 caddy.exe。請先執行：winget install --id CaddyServer.Caddy --exact"
}

function Resolve-TailscalePath {
	$cmd = Get-Command -Name 'tailscale' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
	if ($cmd -and (Test-Path -LiteralPath $cmd.Source -PathType Leaf)) {
		return $cmd.Source
	}

	$candidates = New-Object System.Collections.Generic.List[string]
	foreach ($root in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA)) {
		if ($root) {
			$candidates.Add((Join-Path $root 'Tailscale\tailscale.exe'))
		}
	}
	foreach ($candidate in $candidates) {
		if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
			return $candidate
		}
	}
	throw "找不到 tailscale.exe。請確認 Tailscale 已安裝且在 PATH 中。"
}

function Get-RandomString {
	param(
		[int]$Length,
		[string]$Charset
	)
	$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
	try {
		$buffer = New-Object byte[] 32
		$builder = New-Object System.Text.StringBuilder
		$limit = 256 - (256 % $Charset.Length)
		while ($builder.Length -lt $Length) {
			$rng.GetBytes($buffer)
			foreach ($b in $buffer) {
				if ($b -lt $limit) {
					[void]$builder.Append($Charset[$b % $Charset.Length])
					if ($builder.Length -ge $Length) {
						break
					}
				}
			}
		}
		return $builder.ToString()
	}
	finally {
		$rng.Dispose()
	}
}

function Invoke-NativeCapture {
	param(
		[Parameter(Mandatory = $true)]
		[string]$FilePath,
		[string[]]$Arguments = @(),
		[string]$StandardInput = $null,
		[switch]$HasStandardInput
	)
	$previousPreference = $ErrorActionPreference
	$ErrorActionPreference = 'Continue'
	try {
		if ($HasStandardInput) {
			$raw = $StandardInput | & $FilePath @Arguments 2>&1 | ForEach-Object { "$_" }
		}
		else {
			$raw = & $FilePath @Arguments 2>&1 | ForEach-Object { "$_" }
		}
		$code = $LASTEXITCODE
	}
	finally {
		$ErrorActionPreference = $previousPreference
	}
	return [pscustomobject]@{
		ExitCode = $code
		Output = (@($raw) -join [Environment]::NewLine)
	}
}

function Get-ServeStatusJson {
	param(
		[string]$TailscalePath
	)
	try {
		$result = Invoke-NativeCapture -FilePath $TailscalePath -Arguments @('serve', 'status', '--json')
		if ($result.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($result.Output)) {
			return $null
		}
		return ($result.Output | ConvertFrom-Json)
	}
	catch {
		return $null
	}
}

function Select-FunnelPort {
	param(
		[string]$TailscalePath
	)
	$config = Get-ServeStatusJson -TailscalePath $TailscalePath
	$tcpPorts = @()
	$webKeys = @()
	if ($config) {
		if ($config.PSObject.Properties['TCP'] -and $config.TCP) {
			$tcpPorts = @($config.TCP.PSObject.Properties.Name)
		}
		if ($config.PSObject.Properties['Web'] -and $config.Web) {
			$webKeys = @($config.Web.PSObject.Properties.Name)
		}
	}

	$portIsFree = {
		param([int]$Port)
		if ($tcpPorts -contains "$Port") {
			return $false
		}
		foreach ($key in $webKeys) {
			if ($key -match (':{0}$' -f $Port)) {
				return $false
			}
		}
		return $true
	}

	if (& $portIsFree 443) {
		return 443
	}
	foreach ($port in 8443..8499) {
		if (& $portIsFree $port) {
			return $port
		}
	}
	throw "找不到可用的 Funnel HTTPS 連接埠（443 與 8443-8499 均被占用）。"
}

function Get-FunnelUrl {
	param(
		[string]$TailscalePath,
		[int]$HttpsPort
	)
	try {
		$result = Invoke-NativeCapture -FilePath $TailscalePath -Arguments @('status', '--json')
		if ($result.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($result.Output)) {
			return $null
		}
		$status = $result.Output | ConvertFrom-Json
		$dnsName = [string]$status.Self.DNSName
		if ([string]::IsNullOrWhiteSpace($dnsName)) {
			return $null
		}
		$dnsName = $dnsName.TrimEnd('.')
		if ($HttpsPort -eq 443) {
			return "https://$dnsName/"
		}
		return "https://${dnsName}:$HttpsPort/"
	}
	catch {
		return $null
	}
}

function Start-Watchdog {
	param(
		[int]$ParentPid,
		[int]$CaddyPid,
		[string]$TailscalePath,
		[int]$HttpsPort
	)
	$template = @'
$ErrorActionPreference = 'SilentlyContinue'
Remove-Item -Path Env:CADDY_AUTH_USER, Env:CADDY_AUTH_HASH -ErrorAction SilentlyContinue
$parentId = __PARENT_PID__
$caddyId = __CADDY_PID__
$tailscale = '__TAILSCALE__'
$port = __PORT__
while (Get-Process -Id $parentId -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 700 }
Get-Process -Id $caddyId -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
if ($port -gt 0) { & $tailscale funnel --https=$port off 2>$null | Out-Null }
'@
	$scriptText = $template.
		Replace('__PARENT_PID__', "$ParentPid").
		Replace('__CADDY_PID__', "$CaddyPid").
		Replace('__TAILSCALE__', $TailscalePath.Replace("'", "''")).
		Replace('__PORT__', "$HttpsPort")
	$encoded = [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($scriptText))
	$powershellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
	return (Start-Process -FilePath $powershellExe -ArgumentList @('-NoProfile', '-NonInteractive', '-EncodedCommand', $encoded) -WindowStyle Hidden -PassThru)
}

function Invoke-Cleanup {
	if ($script:CleanupDone) {
		return
	}
	$script:CleanupDone = $true
	Write-Log '正在關閉 Caddy 與本次 Tailscale Funnel 規則...'

	if ($script:CaddyProc) {
		try {
			if (-not $script:CaddyProc.HasExited) {
				Stop-Process -Id $script:CaddyProc.Id -Force -ErrorAction Stop
				Write-Log ("已停止 Caddy（PID {0}）。" -f $script:CaddyProc.Id)
			}
		}
		catch {
			Write-Log ("停止 Caddy 失敗：{0}" -f $_.Exception.Message) 'WARN'
		}
	}

	if ($script:FunnelApplied -and $script:FunnelPort) {
		try {
			$offResult = Invoke-NativeCapture -FilePath $script:TailscalePath -Arguments @('funnel', "--https=$($script:FunnelPort)", 'off')
			if ($offResult.ExitCode -ne 0) {
				Write-Log ("關閉 Funnel 連接埠 {0} 回傳非零（exit {1}）：{2}" -f $script:FunnelPort, $offResult.ExitCode, $offResult.Output.Trim()) 'WARN'
			}
			else {
				Write-Log ("已移除本次 Tailscale Funnel 規則（HTTPS 連接埠 {0}）。" -f $script:FunnelPort)
			}
		}
		catch {
			Write-Log ("關閉 Tailscale Funnel 失敗：{0}" -f $_.Exception.Message) 'ERROR'
		}
	}

	if ($script:WatchdogProc) {
		try {
			if (-not $script:WatchdogProc.HasExited) {
				Stop-Process -Id $script:WatchdogProc.Id -Force -ErrorAction SilentlyContinue
			}
		}
		catch {
		}
	}

	Remove-Item -Path Env:CADDY_AUTH_USER, Env:CADDY_AUTH_HASH -ErrorAction SilentlyContinue
}

$exitCode = 0
try {
	if (-not (Test-Path -LiteralPath $CaddyfilePath -PathType Leaf)) {
		throw "找不到 Caddyfile：$CaddyfilePath"
	}

	$caddyPath = Resolve-CaddyPath
	$script:TailscalePath = Resolve-TailscalePath
	Write-Log ("使用 Caddy：{0}" -f $caddyPath)
	Write-Log ("使用 Tailscale：{0}" -f $script:TailscalePath)

	$existingListener = Get-NetTCPConnection -LocalPort $LocalPort -State Listen -ErrorAction SilentlyContinue
	if ($existingListener) {
		throw "本機連接埠 $LocalPort 已被占用，請先關閉占用該連接埠的程式。"
	}

	$userCharset = 'abcdefghjkmnpqrstuvwxyz23456789'
	$passCharset = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'
	$authUser = 'cg' + (Get-RandomString -Length 6 -Charset $userCharset)
	$authPass = Get-RandomString -Length 16 -Charset $passCharset

	$hashResult = Invoke-NativeCapture -FilePath $caddyPath -Arguments @('hash-password', '--algorithm', 'bcrypt') -StandardInput $authPass -HasStandardInput
	if ($hashResult.ExitCode -ne 0) {
		throw "caddy hash-password 失敗（exit $($hashResult.ExitCode)）。"
	}
	$authHash = (@($hashResult.Output -split "`r?`n") | Where-Object { $_.Trim() -match '^\$2[aby]\$' } | Select-Object -First 1)
	if (-not $authHash) {
		throw "caddy hash-password 未回傳有效 bcrypt 雜湊。"
	}
	$authHash = $authHash.Trim()

	$env:CADDY_AUTH_USER = $authUser
	$env:CADDY_AUTH_HASH = $authHash

	$validateResult = Invoke-NativeCapture -FilePath $caddyPath -Arguments @('validate', '--config', $CaddyfilePath, '--adapter', 'caddyfile')
	if ($validateResult.ExitCode -ne 0) {
		$safeOutput = $validateResult.Output.Replace($authHash, '***')
		throw "Caddyfile 驗證失敗（exit $($validateResult.ExitCode)）：$($safeOutput.Trim())"
	}
	Write-Log 'Caddyfile 驗證通過。'

	$funnelPort = Select-FunnelPort -TailscalePath $script:TailscalePath
	$script:FunnelPort = $funnelPort
	if ($funnelPort -ne 443) {
		Write-Log ("Funnel HTTPS 443 已有既有規則，改用連接埠 {0}，不會覆蓋既有公網入口。" -f $funnelPort) 'WARN'
	}

	$caddyArgs = 'run --config "{0}" --adapter caddyfile' -f $CaddyfilePath
	$script:CaddyProc = Start-Process -FilePath $caddyPath -ArgumentList $caddyArgs -PassThru -WindowStyle Hidden
	Write-Log ("已啟動 Caddy（PID {0}）。" -f $script:CaddyProc.Id)

	$ready = $false
	$deadline = (Get-Date).AddSeconds(10)
	while ((Get-Date) -lt $deadline) {
		if ($script:CaddyProc.HasExited) {
			throw "Caddy 提前結束（exit $($script:CaddyProc.ExitCode)），請確認 $LocalPort 與 Caddyfile 設定。"
		}
		$client = New-Object System.Net.Sockets.TcpClient
		try {
			$connect = $client.BeginConnect('127.0.0.1', $LocalPort, $null, $null)
			if ($connect.AsyncWaitHandle.WaitOne(300) -and $client.Connected) {
				$ready = $true
				break
			}
		}
		catch {
		}
		finally {
			$client.Close()
		}
		if (-not $ready) {
			Start-Sleep -Milliseconds 150
		}
	}
	if (-not $ready) {
		throw "等待 Caddy 監聽 127.0.0.1:$LocalPort 逾時。"
	}
	Write-Log ("Caddy 已開始監聽 http://127.0.0.1:{0}" -f $LocalPort)

	$script:WatchdogProc = Start-Watchdog -ParentPid $PID -CaddyPid $script:CaddyProc.Id -TailscalePath $script:TailscalePath -HttpsPort $funnelPort

	$funnelTarget = "http://127.0.0.1:$LocalPort"
	$funnelResult = Invoke-NativeCapture -FilePath $script:TailscalePath -Arguments @('funnel', '--bg', '--yes', "--https=$funnelPort", $funnelTarget)
	if ($funnelResult.ExitCode -ne 0) {
		Write-Log ("啟動 Tailscale Funnel 失敗（exit {0}）：{1}" -f $funnelResult.ExitCode, $funnelResult.Output.Trim()) 'ERROR'
		Write-Log '若尚未在管理後台啟用 Funnel 權限，請至 https://login.tailscale.com/admin/settings/features 開啟 Funnel，或參考 https://tailscale.com/kb/1223/funnel' 'ERROR'
		throw 'Tailscale Funnel 啟用失敗。'
	}
	$script:FunnelApplied = $true
	Write-Log ("已開啟 Tailscale Funnel：HTTPS 連接埠 {0} -> 本機 {1}" -f $funnelPort, $LocalPort)

	$funnelUrl = Get-FunnelUrl -TailscalePath $script:TailscalePath -HttpsPort $funnelPort

	Write-Host ''
	Write-Host '================ 本次遠端入口資訊 ================'
	Write-Host ("  帳號：{0}" -f $authUser)
	Write-Host ("  密碼：{0}" -f $authPass)
	Write-Host ("  本機測試網址：http://127.0.0.1:{0}" -f $LocalPort)
	if ($funnelUrl) {
		Write-Host ("  Tailscale Funnel 對外網址：{0}" -f $funnelUrl)
	}
	else {
		Write-Host '  Tailscale Funnel 對外網址：（無法自動取得，請執行 tailscale funnel status 查詢）'
	}
	Write-Host ("  Funnel HTTPS 連接埠：{0}" -f $funnelPort)
	Write-Host '=================================================='
	Write-Host ''
	Write-Log '已就緒。按 Ctrl+C 或關閉視窗即可停止 Caddy 並關閉本次 Funnel。'

	while (-not $script:CaddyProc.HasExited) {
		Start-Sleep -Milliseconds 500
	}
	Write-Log ("Caddy 已結束（exit {0}），正在清理。" -f $script:CaddyProc.ExitCode) 'WARN'
	$exitCode = 1
}
catch {
	Write-Log ("錯誤：{0}" -f $_.Exception.Message) 'ERROR'
	if ($_.Exception -is [System.Management.Automation.PipelineStoppedException]) {
		$exitCode = 130
	}
	else {
		$exitCode = 1
	}
}
finally {
	Invoke-Cleanup
}

exit $exitCode
