# Construye la imagen, la sube a ECR y aplica Terraform. Uso, desde la raíz del repo:
#   .\infra\desplegar.ps1
# Requisitos: Docker Desktop abierto, Terraform, infra\piloto.tfvars y la sesión de AWS iniciada con
# "aws login --profile personal" (AWS CLI 2.32 o más nueva).
param([string]$Perfil = "personal", [string]$Region = "us-east-1")

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Paso([string]$Que, [scriptblock]$Comando) {
    Write-Host "`n== $Que" -ForegroundColor Cyan
    & $Comando
    if ($LASTEXITCODE -ne 0) { throw "Falló: $Que" }
}

# "aws login" da credenciales cortas que la CLI renueva sola: Terraform recibe unas frescas cada vez
function Terraform-Aplicar([string[]]$Extra = @()) {
    aws configure export-credentials --profile $Perfil --format powershell | Out-String | Invoke-Expression
    terraform -chdir=infra apply @Vars @Extra
}

if (-not (Test-Path "infra\piloto.tfvars")) { throw "Falta infra\piloto.tfvars (copia piloto.tfvars.example)." }
if (-not (Test-Path "api\pesos\model.onnx")) { throw "Falta el modelo: corre 'visionqc publicar' primero." }

$Cuenta = aws sts get-caller-identity --profile $Perfil --query Account --output text
if ($LASTEXITCODE -ne 0) { throw "Sin sesión en AWS: corre 'aws login --profile $Perfil'." }
if (-not (Select-String -Path "infra\piloto.tfvars" -Pattern $Cuenta -Quiet)) {
    throw "Tu sesión es de la cuenta $Cuenta, que no es la de infra\piloto.tfvars."
}

$Etiqueta = Get-Date -Format "yyyyMMdd-HHmmss"
$Vars = @("-var-file=piloto.tfvars", "-var=region=$Region", "-var=etiqueta_imagen=$Etiqueta")

Paso "Preparar Terraform" { terraform -chdir=infra init -input=false }
Paso "Crear el repositorio de imágenes (escribe yes)" { Terraform-Aplicar "-target=aws_ecr_repository.api" }
$Repo = terraform -chdir=infra output -raw repositorio
$Registro = $Repo.Split("/")[0]
$Imagen = "${Repo}:$Etiqueta"

# Lambda no acepta los manifiestos con "provenance" que Docker agrega por defecto
Paso "Construir la imagen" {
    docker build --platform linux/amd64 --provenance=false -f api/Dockerfile -t $Imagen .
}
Paso "Iniciar sesión en ECR" {
    aws ecr get-login-password --profile $Perfil --region $Region | docker login --username AWS --password-stdin $Registro
}
Paso "Subir la imagen" { docker push $Imagen }
Paso "Crear la infraestructura (revisa el plan y escribe yes)" { Terraform-Aplicar }

$Url = terraform -chdir=infra output -raw url
Paso "Comprobar que responde" { curl.exe --fail --silent --show-error --max-time 60 "${Url}salud" }
Write-Host "`nListo: $Url" -ForegroundColor Green
Write-Host "Clave de acceso: terraform -chdir=infra output -raw clave_acceso"
