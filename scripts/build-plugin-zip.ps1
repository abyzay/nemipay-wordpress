$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$PluginDir = Join-Path $Root "plugin\nemipay-wordpress"
$DistDir = Join-Path $Root "dist"
$ZipPath = Join-Path $DistDir "nemipay-wordpress.zip"

if (-not (Test-Path $PluginDir)) {
    throw "No se encontró el directorio del plugin: $PluginDir"
}

if (-not (Test-Path $DistDir)) {
    New-Item -ItemType Directory -Path $DistDir | Out-Null
}

$VenvPython = Join-Path $Root "backend\.venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

$PyScript = @"
import os
import sys
import time
import zipfile

plugin_dir = os.path.abspath(sys.argv[1])
zip_path = os.path.abspath(sys.argv[2])

excluded_dirs = {"tests", ".git", ".github", "__pycache__", "node_modules"}
excluded_files = {"phpunit.xml.dist", ".DS_Store", "Thumbs.db", ".phpunit.result.cache"}
excluded_exts = {".log", ".tmp", ".bak"}

def write_dir_entry(zf, arc_dir, mtime_src):
    name = arc_dir if arc_dir.endswith("/") else arc_dir + "/"
    dt = time.localtime(os.path.getmtime(mtime_src))[:6]
    zi = zipfile.ZipInfo(name, date_time=dt)
    zi.create_system = 3
    zi.external_attr = (0o40755 << 16) | 0x10
    zf.writestr(zi, b"")

count = 0
with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
    write_dir_entry(zf, "nemipay-wordpress/", plugin_dir)
    for root, dirs, files in os.walk(plugin_dir):
        dirs[:] = sorted(d for d in dirs if d not in excluded_dirs and not d.startswith("."))
        for d in dirs:
            full_dir = os.path.join(root, d)
            rel_dir = os.path.relpath(full_dir, plugin_dir).replace(os.sep, "/")
            write_dir_entry(zf, f"nemipay-wordpress/{rel_dir}/", full_dir)
        for fname in sorted(files):
            if fname in excluded_files or fname.startswith("."):
                continue
            _, ext = os.path.splitext(fname.lower())
            if ext in excluded_exts:
                continue
            full_path = os.path.join(root, fname)
            rel_path = os.path.relpath(full_path, plugin_dir).replace(os.sep, "/")
            arc_name = f"nemipay-wordpress/{rel_path}"
            dt = time.localtime(os.path.getmtime(full_path))[:6]
            zi = zipfile.ZipInfo(arc_name, date_time=dt)
            zi.create_system = 3
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o100644 << 16
            with open(full_path, "rb") as f:
                zf.writestr(zi, f.read(), compress_type=zipfile.ZIP_DEFLATED)
            count += 1

print(f"ZIP_CREATED entries={count} path={zip_path}")
"@

$TempPy = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), "nemipay_build_zip.py")
[System.IO.File]::WriteAllText($TempPy, $PyScript, [System.Text.Encoding]::UTF8)

try {
    & $PythonExe $TempPy $PluginDir $ZipPath
    if ($LASTEXITCODE -ne 0) {
        throw "Falló la generación del paquete ZIP (exit=$LASTEXITCODE)"
    }
} finally {
    if (Test-Path $TempPy) {
        Remove-Item $TempPy -Force
    }
}
