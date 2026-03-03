#!/bin/bash
# Build, push, and deploy backend Lambda functions for DEV environment
set -e

AWS_REGION="us-east-1"
AWS_ACCOUNT_ID="577638353021"
ECR_REPO_NAME="backend-dev"
ECR_REPO_URI="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/${ECR_REPO_NAME}"

# Get git commit SHA and branch for tagging
# Format: dev-<branch>-<commit-sha>-<timestamp>
TIMESTAMP=$(date +%Y%m%d-%H%M%S)
if git rev-parse --git-dir > /dev/null 2>&1; then
  COMMIT_SHA=$(git rev-parse --short HEAD)
  BRANCH_NAME=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "main")
  # Clean branch name (remove special chars, limit length)
  BRANCH_NAME=$(echo "$BRANCH_NAME" | sed 's/[^a-zA-Z0-9-]/-/g' | cut -c1-20)
  IMAGE_TAG="dev-${BRANCH_NAME}-${COMMIT_SHA}-${TIMESTAMP}"
else
  IMAGE_TAG="dev-manual-${TIMESTAMP}"
fi

IMAGE_NAME="backend-dev:${IMAGE_TAG}"
ECR_IMAGE="${ECR_REPO_URI}:${IMAGE_TAG}"

echo "Step 1: Building Docker image..."
docker build --no-cache -t ${IMAGE_NAME} .

echo "Step 2: Tagging for ECR..."
docker tag ${IMAGE_NAME} ${ECR_IMAGE}

echo "Step 3: Logging in to ECR..."
aws ecr get-login-password --region ${AWS_REGION} | docker login --username AWS --password-stdin ${ECR_REPO_URI}

echo "Step 4: Pushing to ECR..."
docker push ${ECR_IMAGE}

echo "Step 5: Updating Lambda functions..."
echo "  Updating rest-backend-dev..."
aws lambda update-function-code \
  --function-name rest-backend-dev \
  --image-uri ${ECR_IMAGE} \
  --region ${AWS_REGION} \
  --output json | jq '{FunctionName: .FunctionName, LastUpdateStatus: .LastUpdateStatus}'

echo "  Updating job-handler-dev..."
aws lambda update-function-code \
  --function-name job-handler-dev \
  --image-uri ${ECR_IMAGE} \
  --region ${AWS_REGION} \
  --output json | jq '{FunctionName: .FunctionName, LastUpdateStatus: .LastUpdateStatus}'

echo ""
echo "Step 6: Waiting for Lambda updates to complete..."
aws lambda wait function-updated-v2 --function-name rest-backend-dev --region ${AWS_REGION}
aws lambda wait function-updated-v2 --function-name job-handler-dev --region ${AWS_REGION}

echo ""
echo "✅ Deployment complete!"
echo "Image: ${ECR_IMAGE}"
echo "Tag: ${IMAGE_TAG}"
echo ""
echo "Check logs:"
echo "  aws logs tail /aws/lambda/rest-backend-dev --region ${AWS_REGION} --since 5m"
echo "  aws logs tail /aws/lambda/job-handler-dev --region ${AWS_REGION} --since 5m"
