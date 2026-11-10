$ErrorActionPreference='Stop'
$proc=$null
try {
 $proc=Start-Process -FilePath (Resolve-Path '.\.venv\Scripts\python.exe').Path -ArgumentList @('manage.py','runserver','127.0.0.1:19000','--noreload','--settings=core.qa_inference_settings') -RedirectStandardOutput 'qa/practica9/rendimiento/staging_server_20261110_stdout.log' -RedirectStandardError 'qa/practica9/rendimiento/staging_server_20261110_stderr.log' -PassThru -WindowStyle Hidden
 $ready=$false
 for($i=0;$i -lt 40;$i++) {try{$a=Invoke-WebRequest -Uri 'http://127.0.0.1:19000/healthz/' -UseBasicParsing -TimeoutSec 2;if($a.StatusCode -eq 200){$ready=$true;break}}catch{};Start-Sleep -Milliseconds 500}
 if(-not $ready){throw 'Servidor QA local no iniciado'}
 & .\.venv\Scripts\python.exe qa/practica9/rendimiento/qa_staging_bestv2_concurrente_20261110.py 2>&1 | Tee-Object -FilePath qa/practica9/rendimiento/qa_staging_bestv2_concurrente_20261110.log
 Write-Output ('CLIENT_EXIT='+$LASTEXITCODE)
} finally {if($proc){Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue}}
