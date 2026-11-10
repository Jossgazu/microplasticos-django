$ErrorActionPreference='Stop'
$container='pfc-qa-postgres-20261110'
$proc=$null
$env:PFC_QA_PG_PORT='15435'
$env:PFC_QA_PG_PASSWORD=[guid]::NewGuid().ToString('N')
try {
 $occupied=docker ps --format '{{.Names}}' | Where-Object {$_ -eq $container};if($occupied){throw 'Contenedor QA ya existe; no modificarlo'}
 $cid=docker run -d --rm --name $container -e POSTGRES_DB=pfcqa -e POSTGRES_USER=pfcqa -e POSTGRES_PASSWORD=$env:PFC_QA_PG_PASSWORD -p '127.0.0.1:15435:5432' postgres:latest
 if($LASTEXITCODE -ne 0){throw 'No se pudo crear PostgreSQL QA'}
 $ready=$false
 for($i=0;$i -lt 80;$i++) {$status=docker exec $container pg_isready -U pfcqa -d pfcqa 2>&1; if($LASTEXITCODE -eq 0){$ready=$true;break};Start-Sleep -Milliseconds 500}
 if(-not $ready){throw 'PostgreSQL QA no se inicio'}
 & .\.venv\Scripts\python.exe manage.py migrate --settings=core.qa_inference_settings --noinput *> qa/practica9/rendimiento/staging_pg_migrate_20261110.log
 if($LASTEXITCODE -ne 0){throw 'Migracion fallida'}
 $proc=Start-Process -FilePath (Resolve-Path '.\.venv\Scripts\python.exe').Path -ArgumentList @('manage.py','runserver','127.0.0.1:19000','--noreload','--settings=core.qa_inference_settings') -RedirectStandardOutput 'qa/practica9/rendimiento/staging_pg_server_20261110_stdout.log' -RedirectStandardError 'qa/practica9/rendimiento/staging_pg_server_20261110_stderr.log' -PassThru -WindowStyle Hidden
 $http=$false
 for($i=0;$i -lt 40;$i++){try{$a=Invoke-WebRequest -Uri 'http://127.0.0.1:19000/healthz/' -UseBasicParsing -TimeoutSec 2;if($a.StatusCode -eq 200){$http=$true;break}}catch{};Start-Sleep -Milliseconds 500}
 if(-not $http){throw 'Django local no disponible'}
 & .\.venv\Scripts\python.exe qa/practica9/rendimiento/qa_staging_bestv2_concurrente_20261110.py 2>&1 | Tee-Object qa/practica9/rendimiento/qa_staging_bestv2_postgres_20261110.log
 Write-Output ('CLIENT_EXIT='+$LASTEXITCODE)
} finally {if($proc){Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue};docker rm -f $container *> $null;Remove-Item Env:\PFC_QA_PG_PASSWORD -ErrorAction SilentlyContinue}
