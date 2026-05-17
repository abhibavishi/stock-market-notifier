#!/bin/bash
# Deploy Lambda function and EventBridge schedule
# Usage: ./deploy.sh
#
# Uses Lambda Layer for dependencies (pandas, yfinance, etc.)
# to keep deployment package small and work around size limits.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
FUNCTION_NAME="stock-notifier"
LAYER_NAME="stock-notifier-deps"
ROLE_NAME="stock-notifier-lambda-role"
RULE_NAME="daily-stock-scan"
REGION="${AWS_REGION:-ap-south-1}"

# Get AWS account ID
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
echo "AWS Account: $ACCOUNT_ID"
echo "Region: $REGION"

# Build the layer and code packages
echo ""
echo "=== Building Lambda packages ==="

# Clean up
rm -rf "$SCRIPT_DIR/layer" "$SCRIPT_DIR/code"
rm -f "$SCRIPT_DIR/lambda_layer.zip" "$SCRIPT_DIR/lambda_function.zip"

# Create layer with dependencies
echo "Creating Lambda Layer with dependencies..."
mkdir -p "$SCRIPT_DIR/layer/python"

pip install -t "$SCRIPT_DIR/layer/python" \
    --platform manylinux2014_x86_64 \
    --implementation cp \
    --python-version 3.11 \
    --only-binary=:all: \
    pandas requests yfinance tabulate lxml \
    --quiet

cd "$SCRIPT_DIR/layer"
zip -r "$SCRIPT_DIR/lambda_layer.zip" . -x "*.pyc" -x "__pycache__/*" > /dev/null
echo "Layer package: $(du -h "$SCRIPT_DIR/lambda_layer.zip" | cut -f1)"

# Create code package
echo "Creating code package..."
mkdir -p "$SCRIPT_DIR/code"
cp "$PROJECT_DIR/nifty50_sma_scan.py" "$SCRIPT_DIR/code/"
cd "$SCRIPT_DIR/code"
zip -r "$SCRIPT_DIR/lambda_function.zip" . > /dev/null
echo "Code package: $(du -h "$SCRIPT_DIR/lambda_function.zip" | cut -f1)"

# Check if role exists
echo ""
echo "=== Setting up IAM role ==="
if aws iam get-role --role-name "$ROLE_NAME" 2>/dev/null; then
    echo "Role $ROLE_NAME already exists"
else
    echo "Creating IAM role..."
    aws iam create-role \
        --role-name "$ROLE_NAME" \
        --assume-role-policy-document file://"$SCRIPT_DIR/trust-policy.json"

    # Attach basic Lambda execution policy
    aws iam attach-role-policy \
        --role-name "$ROLE_NAME" \
        --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole

    echo "Waiting for role to propagate..."
    sleep 10
fi

ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${ROLE_NAME}"

# Publish Lambda Layer
echo ""
echo "=== Publishing Lambda Layer ==="
LAYER_ARN=$(aws lambda publish-layer-version \
    --layer-name "$LAYER_NAME" \
    --description "Dependencies for stock-notifier Lambda (pandas, yfinance, etc.)" \
    --zip-file fileb://"$SCRIPT_DIR/lambda_layer.zip" \
    --compatible-runtimes python3.11 \
    --region "$REGION" \
    --query 'LayerVersionArn' \
    --output text)
echo "Layer ARN: $LAYER_ARN"

# Check if Lambda function exists
echo ""
echo "=== Deploying Lambda function ==="
if aws lambda get-function --function-name "$FUNCTION_NAME" --region "$REGION" 2>/dev/null; then
    echo "Updating existing function code..."
    aws lambda update-function-code \
        --function-name "$FUNCTION_NAME" \
        --zip-file fileb://"$SCRIPT_DIR/lambda_function.zip" \
        --region "$REGION" > /dev/null

    # Wait for update to complete
    echo "Waiting for code update..."
    aws lambda wait function-updated --function-name "$FUNCTION_NAME" --region "$REGION"

    echo "Updating function configuration with layer..."
    aws lambda update-function-configuration \
        --function-name "$FUNCTION_NAME" \
        --layers "$LAYER_ARN" \
        --region "$REGION" > /dev/null
else
    echo "Creating new function..."
    aws lambda create-function \
        --function-name "$FUNCTION_NAME" \
        --runtime python3.11 \
        --handler nifty50_sma_scan.lambda_handler \
        --role "$ROLE_ARN" \
        --zip-file fileb://"$SCRIPT_DIR/lambda_function.zip" \
        --layers "$LAYER_ARN" \
        --timeout 120 \
        --memory-size 512 \
        --region "$REGION"
fi

# Update environment variables (always do this to ensure latest config)
echo ""
echo "=== Configuring environment variables ==="
echo "Note: Set WHATSAPP_PHONE_ID, WHATSAPP_TOKEN, NOTIFY_PHONES via:"
echo "  aws lambda update-function-configuration --function-name $FUNCTION_NAME --region $REGION \\"
echo '    --environment '"'"'{"Variables":{"WHATSAPP_PHONE_ID":"xxx","WHATSAPP_TOKEN":"xxx","NOTIFY_PHONES":"91xxx,91yyy","THRESHOLD_PCT":"3","ENABLE_NOTIFY":"true"}}'"'"

# Create EventBridge rule (9:30 AM IST = 4:00 AM UTC)
echo ""
echo "=== Creating EventBridge schedule ==="
aws events put-rule \
    --name "$RULE_NAME" \
    --schedule-expression "cron(0 4 * * ? *)" \
    --state ENABLED \
    --description "Daily stock market scan at 9:30 AM IST" \
    --region "$REGION" || true

# Add Lambda permission for EventBridge
echo "Adding Lambda permission for EventBridge..."
aws lambda add-permission \
    --function-name "$FUNCTION_NAME" \
    --statement-id eventbridge-invoke \
    --action lambda:InvokeFunction \
    --principal events.amazonaws.com \
    --source-arn "arn:aws:events:${REGION}:${ACCOUNT_ID}:rule/${RULE_NAME}" \
    --region "$REGION" 2>/dev/null || echo "Permission may already exist"

# Add Lambda as target
echo "Setting Lambda as EventBridge target..."
LAMBDA_ARN="arn:aws:lambda:${REGION}:${ACCOUNT_ID}:function:${FUNCTION_NAME}"
aws events put-targets \
    --rule "$RULE_NAME" \
    --targets "Id=1,Arn=${LAMBDA_ARN}" \
    --region "$REGION"

echo ""
echo "=== Deployment complete ==="
echo "Function: $FUNCTION_NAME"
echo "Layer: $LAYER_ARN"
echo "Schedule: Daily at 9:30 AM IST (4:00 AM UTC)"
echo ""
echo "Test manually with:"
echo "  aws lambda invoke --function-name $FUNCTION_NAME --region $REGION /dev/stdout"
