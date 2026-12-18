# Start the local RVC voice worker (woyanisha08 ONNX) if it is not healthy.
# ASCII only: Windows PowerShell 5 reads BOM-less files as ANSI.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$root = "C:\Users\26512\OneDrive\Documents\deepseek-harness\default-workspace\eel-replica"
$py = "C:\Users\26512\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
$rvcpy = "D:\EEL-RVC\venv\Scripts\python.exe"
$log = Join-Path $root "runs\rvc\start.log"
$url = "http://127.0.0.1:5057/health"

function Write-Log([string]$message) {
    Add-Content -Path $log -Value ((Get-Date -Format s) + " " + $message) -Encoding utf8
}

function Test-Rvc {
    & $py -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:5057/health', timeout=2).status == 200 else 1)" 2>$null
    return ($LASTEXITCODE -eq 0)
}

New-Item -ItemType Directory -Force -Path (Join-Path $root "runs\rvc") | Out-Null
if (Test-Rvc) {
    Write-Log "RVC worker already healthy"
    exit 0
}
if (-not (Test-Path -LiteralPath $rvcpy)) {
    Write-Log "RVC venv python missing: $rvcpy"
    exit 1
}
$env:KMP_DUPLICATE_LIB_OK = "TRUE"
$outlog = Join-Path $root "runs\rvc\worker.out.log"
$errlog = Join-Path $root "runs\rvc\worker.err.log"
$rvcArgs = @(
    "scripts/rvc_server.py",
    "--host", "127.0.0.1",
    "--port", "5057",
    "--model", "D:\EEL-RVC\woyanisha08\woyanisha08_fixed.onnx",
    "--index", "D:\EEL-RVC\woyanisha08\woyanisha08_added_IVF156_Flat_nprobe_1_woyanisha08_v2.index",
    "--vec", "D:\EEL-RVC\models\vec-768-layer-12.onnx",
    "--models-dir", "D:\EEL-RVC\models",
    "--sampling-rate", "40000",
    "--hop-size", "512",
    "--device", "cpu",
    "--index-rate", "0.6",
    "--f0-method", "rmvpe",
    "--protect", "0.33",
    "--log-file", (Join-Path $root "runs\rvc\worker.log")
)
Start-Process -FilePath $rvcpy -ArgumentList $rvcArgs -WorkingDirectory $root `
    -WindowStyle Hidden -RedirectStandardOutput $outlog -RedirectStandardError $errlog
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Seconds 1
    if (Test-Rvc) {
        Write-Log "RVC worker started and healthy"
        exit 0
    }
}
Write-Log "RVC worker did not become healthy; see runs\rvc\worker.err.log"
exit 1
