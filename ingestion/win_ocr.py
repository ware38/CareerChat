"""한국어 Windows OCR. 이미지 조각은 임시 디렉터리에서만 처리한다."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from PIL import Image, ImageOps

_COMMAND = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$method = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'
} | Select-Object -First 1
function Wait-OcrOperation($op, [type]$type) {
    $task = $method.MakeGenericMethod($type).Invoke($null, @($op))
    $task.GetAwaiter().GetResult()
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('ko'))
if (!$engine) { throw 'Korean OCR unavailable' }
foreach ($path in Get-ChildItem -LiteralPath $env:CAREER_OCR_TEMP -Filter '*.png' | Sort-Object Name) {
    $f = Wait-OcrOperation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path.FullName)) ([Windows.Storage.StorageFile])
    $s = Wait-OcrOperation ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Wait-OcrOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Wait-OcrOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $result = Wait-OcrOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    foreach ($line in $result.Lines) { $line.Text }
    $bitmap.Dispose()
    $s.Dispose()
}
"""


def white_background(image):
    part = image.convert("RGBA")
    tile = Image.new("RGB", part.size, "white")
    tile.paste(part, mask=part.getchannel("A"))
    return tile


def tiles(image):
    """가능하면 글자 획을 피해서 자르고, 작은 이미지는 확대한다."""
    w, h = image.size
    if w*h > 30000000 or w > 4000 or h > 24000:
        raise ValueError("OCR 이미지 크기 초과")
    scale = min(2, max(1, 1500 / w))
    height = int(3000 / scale)
    y = 0
    while y < h:
        end = min(h, y + height)
        if end < h:
            band = white_background(image.crop((0, end-160, w, end))).convert("L")
            # 같은 색의 수평 여백을 우선한다. 여백이 없으면 대비가 가장 작은 행을 고른다.
            def contrast(i):
                low, high = band.crop((0, i-2, w, i+2)).getextrema()
                return high-low
            end -= 160 - min(range(158, 1, -1), key=contrast)
        tile = white_background(image.crop((0, y, w, end)))
        if scale > 1:
            tile = tile.resize((round(w*scale), round(tile.height*scale)), Image.Resampling.LANCZOS)
        yield ImageOps.autocontrast(tile.convert("L")).convert("RGB")
        y = end


def recognize(data):
    with TemporaryDirectory() as tmp:
        with Image.open(data) as image:
            for i, tile in enumerate(tiles(image)):
                tile.save(Path(tmp)/f"{i:03}.png")
        result = subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",_COMMAND],
                                env={**os.environ,"CAREER_OCR_TEMP":tmp},capture_output=True,
                                timeout=90,encoding="utf-8-sig",errors="replace")
        if result.returncode:
            raise ValueError("Windows OCR 오류: "+result.stderr[:180])
        return result.stdout.strip()
