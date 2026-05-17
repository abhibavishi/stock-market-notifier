#!/bin/bash
# Package Lambda function with dependencies in a Layer
# This approach separates dependencies from code for better deployment

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
LAYER_DIR="$SCRIPT_DIR/layer"
CODE_DIR="$SCRIPT_DIR/code"
LAYER_ZIP="$SCRIPT_DIR/lambda_layer.zip"
CODE_ZIP="$SCRIPT_DIR/lambda_function.zip"

echo "Cleaning up previous build..."
rm -rf "$LAYER_DIR" "$CODE_DIR"
rm -f "$LAYER_ZIP" "$CODE_ZIP"

# Create layer with dependencies
echo "Creating Lambda Layer with dependencies..."
mkdir -p "$LAYER_DIR/python"

# Use a clean pip install targeting Lambda runtime
pip install -t "$LAYER_DIR/python" \
    --platform manylinux2014_x86_64 \
    --implementation cp \
    --python-version 3.11 \
    --only-binary=:all: \
    pandas \
    requests \
    yfinance \
    tabulate \
    lxml \
    --quiet

echo "Creating layer zip..."
cd "$LAYER_DIR"
zip -r "$LAYER_ZIP" . -x "*.pyc" -x "__pycache__/*" > /dev/null

echo "Layer created: $LAYER_ZIP"
echo "Layer size: $(du -h "$LAYER_ZIP" | cut -f1)"

# Create code package (just the script)
echo ""
echo "Creating code package..."
mkdir -p "$CODE_DIR"
cp "$PROJECT_DIR/nifty50_sma_scan.py" "$CODE_DIR/"

cd "$CODE_DIR"
zip -r "$CODE_ZIP" . > /dev/null

echo "Code package created: $CODE_ZIP"
echo "Code size: $(du -h "$CODE_ZIP" | cut -f1)"
