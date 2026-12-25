param(
  [string]$BucketName = "",
  [string]$ServiceAccountName = "mewgenics-sync-sa",
  [string]$FunctionName = "mewgenics-sync-fn",
  [string]$GatewayName = "mewgenics-sync-gw",
  [string]$SyncToken = ""
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command yc -ErrorAction SilentlyContinue)) {
  Write-Error "yc CLI не найден. Установите его или выполните деплой через веб-консоль по инструкции DEPLOY_YANDEX.md"
  exit 1
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $scriptDir

if (-not $BucketName) {
  $suffix = -join ((48..57) + (97..122) | Get-Random -Count 6 | ForEach-Object { [char]$_ })
  $BucketName = "mewgenics-saves-$suffix"
}
if (-not $SyncToken) {
  $bytes = New-Object byte[] 32
  [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  $SyncToken = ([System.BitConverter]::ToString($bytes) -replace "-", "").ToLower()
}

Write-Host "1. Building & packing function.zip..."
npm run pack
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "2. Creating/checking Service Account: $ServiceAccountName"
$saJson = yc iam service-account get $ServiceAccountName --format json 2>$null
if (-not $saJson) {
  $saJson = yc iam service-account create --name $ServiceAccountName --format json
}
$sa = $saJson | ConvertFrom-Json
$saId = $sa.id
$folderId = $sa.folder_id

Write-Host "3. Granting storage.editor & functions.functionInvoker roles..."
yc resource-manager folder add-access-binding $folderId --role storage.editor --subject "serviceAccount:$saId" | Out-Null
yc resource-manager folder add-access-binding $folderId --role functions.functionInvoker --subject "serviceAccount:$saId" | Out-Null

Write-Host "4. Creating static S3 access key..."
$keyObj = yc iam access-key create --service-account-name $ServiceAccountName --format json | ConvertFrom-Json
$ak = $keyObj.access_key.key_id
$sk = $keyObj.secret

Write-Host "5. Creating private Object Storage bucket: $BucketName"
yc storage bucket create --name $BucketName --default-storage-class standard --public-read=false --public-list=false --public-config-read=false | Out-Null

Write-Host "6. Creating Cloud Function: $FunctionName"
$fnJson = yc serverless function get $FunctionName --format json 2>$null
if (-not $fnJson) {
  $fnJson = yc serverless function create --name $FunctionName --format json
}
$fnId = ($fnJson | ConvertFrom-Json).id

Write-Host "7. Deploying function version (nodejs22)..."
yc serverless function version create `
  --function-name $FunctionName `
  --runtime nodejs22 `
  --entrypoint dist/handler.handler `
  --memory 256m `
  --execution-timeout 30s `
  --source-path function.zip `
  --environment "SYNC_TOKEN=$SyncToken,S3_BUCKET=$BucketName,S3_ENDPOINT=https://storage.yandexcloud.net,S3_REGION=ru-central1,S3_ACCESS_KEY_ID=$ak,S3_SECRET_ACCESS_KEY=$sk" | Out-Null

Write-Host "8. Deploying API Gateway: $GatewayName"
$spec = Get-Content "openapi.template.yaml" -Raw
$spec = $spec.Replace('${FUNCTION_ID}', $fnId).Replace('${SERVICE_ACCOUNT_ID}', $saId)
$spec | Set-Content -Path "openapi.yaml" -Encoding UTF8

$gwJson = yc serverless api-gateway get $GatewayName --format json 2>$null
if (-not $gwJson) {
  $gwJson = yc serverless api-gateway create --name $GatewayName --spec openapi.yaml --format json
} else {
  $gwJson = yc serverless api-gateway update --name $GatewayName --spec openapi.yaml --format json
}
$domain = ($gwJson | ConvertFrom-Json).domain
$url = "https://$domain"

Write-Host ""
Write-Host "=== DONE ==="
Write-Host "API URL:    $url"
Write-Host "BUCKET:     $BucketName"
Write-Host "SYNC_TOKEN: $SyncToken (save this privately!)"
Write-Host ""
Write-Host "Testing POST $url/api/auth/register..."
$reg = Invoke-RestMethod -Method Post -Uri "$url/api/auth/register" -TimeoutSec 20
Write-Host "OK! userId=$($reg.userId)"
