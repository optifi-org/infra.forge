# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
python "$ScriptDir\src\forge.py" @args
