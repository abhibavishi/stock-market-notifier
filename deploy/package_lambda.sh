#!/bin/bash
# Package Lambda function with dependencies
# Usage: ./package_lambda.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
PACKAGE_DIR="$SCRIPT_DIR/package"
OUTPUT_ZIP="$SCRIPT_DIR/lambda_function.zip"

echo "Cleaning up previous build..."
rm -rf "$PACKAGE_DIR"
rm -f "$OUTPUT_ZIP"

echo "Creating package directory..."
mkdir -p "$PACKAGE_DIR"

echo "Installing dependencies..."
pip install -t "$PACKAGE_DIR" \
    pandas \
    requests \
    yfinance \
    tabulate \
    lxml \
    html5lib \
    --quiet

echo "Copying source code..."
cp "$PROJECT_DIR/nifty50_sma_scan.py" "$PACKAGE_DIR/"

echo "Creating deployment zip..."
cd "$PACKAGE_DIR"
zip -r "$OUTPUT_ZIP" . -x "*.pyc" -x "__pycache__/*" -x "*.dist-info/*" -x "*.egg-info/*" > /dev/null

echo "Package created: $OUTPUT_ZIP"
echo "Size: $(du -h "$OUTPUT_ZIP" | cut -f1)"
