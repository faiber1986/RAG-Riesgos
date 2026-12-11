param(
    [Parameter(Mandatory=$true)]
    [string]$ProjectId,

    [Parameter(Mandatory=$false)]
    [string]$BucketName = "$ProjectId-riskrag-prod-seed"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$TempDir = Join-Path $env:TEMP "riskrag_seeds"

New-Item -ItemType Directory -Force -Path $TempDir | Out-Null

Write-Host "==> Verificando carpetas de datos pre-ingeridos en $RepoRoot ..." -ForegroundColor Cyan
$Neo4jPath = Join-Path $RepoRoot "neo4j_data"
$QdrantPath = Join-Path $RepoRoot "qdrant_data"

if (-not (Test-Path $Neo4jPath)) { throw "No existe $Neo4jPath" }
if (-not (Test-Path $QdrantPath)) { throw "No existe $QdrantPath" }

$Neo4jArchive = Join-Path $TempDir "neo4j_seed.tar.gz"
$QdrantArchive = Join-Path $TempDir "qdrant_seed.tar.gz"

Write-Host "==> Empaquetando neo4j_data -> $Neo4jArchive ..." -ForegroundColor Cyan
tar -czf $Neo4jArchive -C $Neo4jPath .

Write-Host "==> Empaquetando qdrant_data -> $QdrantArchive ..." -ForegroundColor Cyan
tar -czf $QdrantArchive -C $QdrantPath .

Write-Host "==> Subiendo snapshots a gs://$BucketName/ ..." -ForegroundColor Cyan
gcloud storage cp $Neo4jArchive "gs://$BucketName/neo4j_seed.tar.gz" --project=$ProjectId
gcloud storage cp $QdrantArchive "gs://$BucketName/qdrant_seed.tar.gz" --project=$ProjectId

Write-Host "==> Listo. Snapshots disponibles en gs://$BucketName/" -ForegroundColor Green
