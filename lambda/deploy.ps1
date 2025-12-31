# PowerShell deployment script for Document Expiration Lambda Function
# This script deploys the Lambda function using AWS SAM

$ErrorActionPreference = "Stop"

Write-Host "🚀 Starting Lambda deployment..." -ForegroundColor Cyan

# Check if AWS CLI is installed
try {
    $awsPath = Get-Command aws.exe -ErrorAction SilentlyContinue

if (-not $awsPath) {
    Write-Error "AWS CLI not found. Please install it or add it to your PATH."
    exit 1
}
    aws --version | Out-Null
} catch {
    Write-Host "❌ AWS CLI is not installed. Please install it first." -ForegroundColor Red
    exit 1
}

# Check if SAM CLI is installed
try {
    sam --version | Out-Null
} catch {
    Write-Host "❌ AWS SAM CLI is not installed. Please install it first." -ForegroundColor Red
    Write-Host "Install with: pip install aws-sam-cli" -ForegroundColor Yellow
    exit 1
}

# Check if .env file exists
$envFile = Join-Path (Split-Path $PSScriptRoot -Parent) ".env"
if (-not (Test-Path $envFile)) {
    Write-Host "⚠️  Warning: .env file not found. Make sure to set environment variables." -ForegroundColor Yellow
}

# Load environment variables from .env file
if (Test-Path $envFile) {
    Get-Content $envFile | ForEach-Object {
        if ($_ -match '^\s*([^#][^=]+)=(.*)$') {
            $name = $matches[1].Trim()
            $value = $matches[2].Trim()
            [Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
}

# Validate required environment variables
$requiredVars = @("DB_HOST", "DB_NAME", "DB_USERNAME", "DB_PASSWORD")
$missingVars = @()

foreach ($var in $requiredVars) {
    if (-not [Environment]::GetEnvironmentVariable($var, "Process")) {
        $missingVars += $var
    }
}

if ($missingVars.Count -gt 0) {
    Write-Host "❌ Missing required environment variables: $($missingVars -join ', ')" -ForegroundColor Red
    exit 1
}

$dbPort = [Environment]::GetEnvironmentVariable("DB_PORT", "Process")
if (-not $dbPort) {
    $dbPort = "5432"
}

Write-Host "📦 Building Lambda package..." -ForegroundColor Cyan
sam build

Write-Host "🚀 Deploying Lambda function..." -ForegroundColor Cyan
sam deploy `
    --stack-name document-expiration-stack `
    --capabilities CAPABILITY_IAM `
    --parameter-overrides `
        "DatabaseHost=$([Environment]::GetEnvironmentVariable('DB_HOST', 'Process'))" `
        "DatabaseName=$([Environment]::GetEnvironmentVariable('DB_NAME', 'Process'))" `
        "DatabaseUsername=$([Environment]::GetEnvironmentVariable('DB_USERNAME', 'Process'))" `
        "DatabasePassword=$([Environment]::GetEnvironmentVariable('DB_PASSWORD', 'Process'))" `
        "DatabasePort=$dbPort" `
    --resolve-s3

Write-Host "✅ Deployment completed successfully!" -ForegroundColor Green
Write-Host "📋 Function ARN: Check AWS Console or CloudFormation stack outputs" -ForegroundColor Cyan

