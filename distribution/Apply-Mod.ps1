[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string] $OriginalGame,
    [string] $Key = 'C'
)

$ErrorActionPreference = 'Stop'

function Get-Sha256([byte[]] $Data) {
    $hasher = [System.Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($hasher.ComputeHash($Data)).Replace('-', '').ToLowerInvariant()
    } finally {
        $hasher.Dispose()
    }
}

function Convert-HexToBytes([string] $Hex) {
    if ($Hex -cnotmatch '\A(?:[0-9a-f]{2})+\z') {
        throw 'パッチデータに不正なバイト列があります。'
    }
    $bytes = [byte[]]::new($Hex.Length / 2)
    for ($index = 0; $index -lt $bytes.Length; $index++) {
        $bytes[$index] = [Convert]::ToByte($Hex.Substring($index * 2, 2), 16)
    }
    return ,$bytes
}

try {
    if (-not $OriginalGame) {
        $besideScript = Join-Path $PSScriptRoot 'th165.exe'
        if ([IO.File]::Exists($besideScript)) {
            $OriginalGame = $besideScript
        } else {
            Add-Type -AssemblyName System.Windows.Forms
            $picker = [System.Windows.Forms.OpenFileDialog]::new()
            try {
                $picker.Title = '秘封ナイトメアダイアリーの th165.exe を選択'
                $picker.Filter = '秘封ナイトメアダイアリー (th165.exe)|th165.exe'
                if ($picker.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) {
                    return
                }
                $OriginalGame = $picker.FileName
            } finally {
                $picker.Dispose()
            }
        }
    }
    if (Test-Path -LiteralPath $OriginalGame -PathType Container) {
        $OriginalGame = Join-Path $OriginalGame 'th165.exe'
    }
    $source = (Get-Item -LiteralPath $OriginalGame).FullName
    if ([IO.Path]::GetFileName($source) -ine 'th165.exe') {
        throw '原作の th165.exe を選択してください。'
    }

    $manifestPath = Join-Path $PSScriptRoot 'teleport-patch.json'
    $patch = Get-Content -Raw -LiteralPath $manifestPath -Encoding UTF8 | ConvertFrom-Json
    if ($patch.format -ne 1) {
        throw 'このパッチ形式には対応していません。ZIPを展開し直してください。'
    }
    $variantProperty = $patch.variants.PSObject.Properties[$Key.ToUpperInvariant()]
    if ($null -eq $variantProperty) {
        $keys = $patch.variants.PSObject.Properties.Name -join ', '
        throw "指定できるキーボードキーは $keys です。"
    }
    $variant = $variantProperty.Value
    $original = [IO.File]::ReadAllBytes($source)
    if ($original.Length -ne $patch.source_size -or (Get-Sha256 $original) -cne $patch.source_sha256) {
        throw 'この th165.exe はパッチの対応版と一致しません。この配布版は確認済みの通常版 v1.00a に対応しています。'
    }

    $extra = Convert-HexToBytes $variant.append
    $result = [byte[]]::new($original.Length + $extra.Length)
    [Array]::Copy($original, $result, $original.Length)
    [Array]::Copy($extra, 0, $result, $original.Length, $extra.Length)
    foreach ($write in $variant.writes) {
        $offset = [int] $write[0]
        $bytes = Convert-HexToBytes $write[1]
        if ($offset -lt 0 -or $offset -gt $original.Length - $bytes.Length) {
            throw 'パッチデータに範囲外の書き込みが含まれています。'
        }
        [Array]::Copy($bytes, 0, $result, $offset, $bytes.Length)
    }
    if ((Get-Sha256 $result) -cne $variant.sha256) {
        throw '生成したデータが照合結果と一致しません。ZIPを展開し直してください。'
    }

    $directory = [IO.Path]::GetDirectoryName($source)
    $destination = Join-Path $directory 'th165-teleport.exe'
    $existing = [IO.File]::Exists($destination)
    if ($existing) {
        $signature = Convert-HexToBytes $patch.signature
        $current = [IO.File]::ReadAllBytes($destination)
        if ($current.Length -lt ($original.Length + $signature.Length) -or
            [BitConverter]::ToString($current, $original.Length, $signature.Length) -cne [BitConverter]::ToString($signature)) {
            throw '同名の別ファイルがあるため、th165-teleport.exe を生成できません。'
        }
        if ((Get-Sha256 $current) -ceq $variant.sha256) {
            Write-Host "作成済みです。 $destination"
            return
        }
    }

    $temporary = Join-Path $directory ('teleport-' + [Guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllBytes($temporary, $result)
        if ($existing) {
            [IO.File]::Replace($temporary, $destination, [NullString]::Value)
        } else {
            [IO.File]::Move($temporary, $destination)
        }
    } finally {
        [IO.File]::Delete($temporary)
    }
    Write-Host "作成しました。 $destination"
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
