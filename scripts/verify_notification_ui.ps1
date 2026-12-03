# Optional Windows/Edge UI verification. Input JSON (including private fixture
# credentials) arrives on stdin only. Do not supply credentials as arguments.
$ErrorActionPreference = 'Stop'
$browser = $null
$socket = $null
$stage = 'input validation'
$sequence = 0

function Invoke-Cdp {
    param([string]$Method, [hashtable]$Parameters = @{})
    $script:sequence += 1
    $identifier = $script:sequence
    $request = @{ id = $identifier; method = $Method; params = $Parameters } | ConvertTo-Json -Depth 20 -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($request)
    $segment = [System.ArraySegment[byte]]::new($bytes)
    $deadline = [System.Threading.CancellationTokenSource]::new(90000)
    try {
        $socket.SendAsync($segment, [System.Net.WebSockets.WebSocketMessageType]::Text, $true, $deadline.Token).GetAwaiter().GetResult() | Out-Null
        do {
            $buffer = [byte[]]::new(65536)
            $message = [System.IO.MemoryStream]::new()
            try {
                do {
                    $received = $socket.ReceiveAsync([System.ArraySegment[byte]]::new($buffer), $deadline.Token).GetAwaiter().GetResult()
                    if ($received.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) { throw 'Browser connection closed.' }
                    $message.Write($buffer, 0, $received.Count)
                } while (-not $received.EndOfMessage)
                $reply = [System.Text.Encoding]::UTF8.GetString($message.ToArray()) | ConvertFrom-Json
            } finally { $message.Dispose() }
        } while ($reply.id -ne $identifier)
        if ($reply.error -or $reply.result.exceptionDetails) { throw 'Browser command failed.' }
        return $reply.result
    } finally { $deadline.Dispose() }
}

try {
    $fixture = [Console]::In.ReadToEnd() | ConvertFrom-Json
    if (-not $fixture.url) { $fixture | Add-Member -NotePropertyName url -NotePropertyValue 'http://127.0.0.1:8000/' }
    if ($fixture.url -ne 'http://127.0.0.1:8000/' -or -not $fixture.password -or -not $fixture.email -or -not $fixture.customerTwoEmail -or -not $fixture.staffEmail) {
        throw 'Invalid QA configuration.'
    }
    $edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
    if (-not (Test-Path -LiteralPath $edge)) { throw 'Edge is unavailable.' }
    $qaRootPath = Join-Path (Split-Path $PSScriptRoot -Parent) 'build'
    New-Item -ItemType Directory -Path $qaRootPath -Force | Out-Null
    $qaProfilePath = Join-Path $qaRootPath ('edge-qa-' + [Guid]::NewGuid().ToString('N'))
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
    $listener.Stop()
    $stage = 'headless browser startup'
    $arguments = @('--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--remote-debugging-address=127.0.0.1', "--remote-debugging-port=$port", ('--user-data-dir="{0}"' -f $qaProfilePath), $fixture.url)
    $browser = Start-Process -FilePath $edge -ArgumentList $arguments -WindowStyle Hidden -PassThru
    $target = $null
    for ($attempt = 0; $attempt -lt 100; $attempt++) {
        try {
            $targets = Invoke-RestMethod -Uri "http://127.0.0.1:$port/json/list" -TimeoutSec 1
            $target = $targets | Where-Object { $_.type -eq 'page' } | Select-Object -First 1
            if ($target.webSocketDebuggerUrl) { break }
        } catch { }
        Start-Sleep -Milliseconds 100
    }
    if (-not $target.webSocketDebuggerUrl) { throw 'Browser debugging endpoint unavailable.' }
    $socket = [System.Net.WebSockets.ClientWebSocket]::new()
    $connectDeadline = [System.Threading.CancellationTokenSource]::new(10000)
    try {
        $socket.ConnectAsync([Uri]$target.webSocketDebuggerUrl, $connectDeadline.Token).GetAwaiter().GetResult() | Out-Null
    } finally { $connectDeadline.Dispose() }
    $stage = 'page navigation and application startup'
    $ready = $false
    for ($attempt = 0; $attempt -lt 100; $attempt++) {
        try {
            $page = Invoke-Cdp 'Runtime.evaluate' @{expression="document.readyState === 'complete' && typeof loadBarbers === 'function'"; returnByValue=$true}
            if ($page.result.value -eq $true) { $ready = $true; break }
        } catch { }
        Start-Sleep -Milliseconds 100
    }
    if (-not $ready) { throw 'Application page did not finish loading.' }
    $stage = 'notification failure browser workflow'
    # Conversion escapes JSON correctly. The resulting expression exists only in
    # process/socket memory and is never written or echoed.
    $privateJson = $fixture | ConvertTo-Json -Compress
    $program = @'
(async () => {
 const fixture = __PRIVATE_FIXTURE__;
 const get = id => document.getElementById(id);
 const assert = (value,message) => {if (!value) throw Error(message);};
 const until = async test => {const end=Date.now()+15000; while(!test()) {if(Date.now()>end)throw Error('timeout'); await new Promise(r=>setTimeout(r,50));}};
 try {
  await until(()=>get('email') && [...get('barber').options].some(option=>option.value===fixture.barberId));
  get('email').value=fixture.staffEmail; get('password').value=fixture.password;
  get('login-form').requestSubmit(); await until(()=>!get('staff-section').hidden);
  get('staff-barber').value=fixture.barberId;
  get('staff-failures-button').click();
  await until(()=>get('staff-failures').textContent.includes(fixture.appointmentId));
  const text=get('staff-failures').textContent;
  assert(text.includes('confirmation failed') && text.includes('reminder failed'),'Failure types absent');
  assert(text.includes(fixture.email),'Contact absent');
  get('logout-button').click();
  assert(get('staff-failures').textContent==='','Logout retained contacts');
  get('email').value=fixture.customerTwoEmail; get('password').value=fixture.password;
  get('login-form').requestSubmit(); await until(()=>get('login-form').hidden);
  assert(get('staff-section').hidden && get('staff-failures').textContent==='','Customer saw staff contacts');
  return {passed:true};
 } catch(error) {return {passed:false,stage:'notification failure visibility/privacy'};}
})()

'@
    $program = $program.Replace('__PRIVATE_FIXTURE__', $privateJson)
    $result = Invoke-Cdp 'Runtime.evaluate' @{expression=$program; awaitPromise=$true; returnByValue=$true; timeout=90000; userGesture=$true}
    if (-not $result.result.value.passed) { $stage = [string]$result.result.value.stage; throw 'Browser assertions failed.' }
    Write-Output 'PASS: real Edge confirmation/reminder failure types, staff contact view and logout/customer privacy.'
} catch {
    Write-Output "FAIL: Browser QA failed at $stage. Private values were not printed."
    exit 1
} finally {
    if ($socket -and $socket.State -eq [System.Net.WebSockets.WebSocketState]::Open) {
        $closeDeadline = [System.Threading.CancellationTokenSource]::new(2000)
        try {
            $closeBytes = [System.Text.Encoding]::UTF8.GetBytes('{"id":2147483646,"method":"Browser.close"}')
            $socket.SendAsync([System.ArraySegment[byte]]::new($closeBytes), [System.Net.WebSockets.WebSocketMessageType]::Text, $true, $closeDeadline.Token).GetAwaiter().GetResult() | Out-Null
            if ($browser) { $null = $browser.WaitForExit(2000) }
        } catch { } finally { $closeDeadline.Dispose() }
    }
    if ($socket) { $socket.Dispose() }
    if ($browser -and -not $browser.HasExited) { Stop-Process -Id $browser.Id -ErrorAction SilentlyContinue }
}
